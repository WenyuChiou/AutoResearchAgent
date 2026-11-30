// Run record page: the two fields the backend added to the coverage-stop row (rounds_with_accepted_truncation,
// accepted_truncations) and the recent_complete text have labels in zh, en and tw, and the row never calls a round complete
// that passed only by acknowledgment. The shape is fixtures/truncation_ack_shapes.json (record_row), tied to the backend by
// test_truncation_ack_shapes.py. No network.
'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const vm = require('node:vm');
const {read} = require('./v1_feedback_harness.cjs');

const SHAPES = JSON.parse(read('fixtures/truncation_ack_shapes.json'));
const MARK = '⁠';
const claimsComplete = text => /完整|已完成|充分|已通过|\b(complete(d)?|sufficient|exhaustive)\b/i.test(text.replace(/不完整|incomplete/gi, ''));

function recordContext(lang) {
 const context = vm.createContext({
  esc: value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;'), apps: [{lang}], console: {warn() {}},
  rt: {ref: 'project-aaaa1111'}, projectPath: () => '', liveRequest: () => new Promise(() => {}), document: {addEventListener() {}}, setTimeout: () => 0, clearTimeout() {}, v1S1Record: () => ({})});
 vm.runInContext(read('wiki-v1-text.js') + '\n' + read('wiki-harness-record.js'), context);
 return context;
}
test('run record: the two new fields and the recent-sweep text have labels in all three languages, never the raw field names', () => {
 const row = SHAPES.record_row.row;
 const want = {
  zh: ['靠确认通过的轮数（不完整） 1', '已确认接受的截断 ', '否：靠研究者确认的截断通过，不完整'],
  en: ['Rounds passed by acknowledgment (incomplete) 1', 'Accepted result limits ', 'No: passed only by a researcher-confirmed result limit, incomplete'],
  tw: ['靠確認通過的輪數（不完整） 1', '已確認接受的截斷 ', '否：靠研究者確認的截斷通過，不完整']
 };
 for (const lang of ['zh', 'en', 'tw']) {
  const context = recordContext(lang);
  const text = context.wikiRecRowText(row);
  for (const part of want[lang]) assert.ok(text.includes(part), `${lang}: ${part}\n${text}`);
  assert.ok(!/rounds_with_accepted_truncation|accepted_truncations/.test(text), `${lang}: raw field names in\n${text}`);
  assert.ok(text.includes(row.value.accepted_truncations[0]), `${lang}: the backend sentence, whole`);
  assert.ok(!text.includes('["'), `${lang}: not a JSON dump`);
  assert.ok(!text.includes(MARK), `${lang}: no fallback text`);
  const outside = text.replace(row.value.accepted_truncations[0], '');
  assert.ok(!claimsComplete(outside), `${lang}: claims complete\n${outside}`);
 }
});

test('run record: a recent_complete true or false stays a plain yes or no, and other texts are not touched', () => {
 const context = recordContext('en');
 const text = context.wikiRecRowText({value: {rounds: 2, recent_complete: true, blockers: 0}});
 assert.match(text, /Yes/);
 assert.equal(context.wikiRecRowText({value: {recent_complete: false}}).includes('No'), true);
 assert.ok(context.wikiRecRowText({value: {next_allowed_action: 'screen'}}).includes('screen'));
});

test('run record: every other field renders exactly as before the change (baseline rendered by the code at e80d1c36)', () => {
 const baseline = JSON.parse(read('fixtures/record_render_baseline.json'));
 for (const lang of ['zh', 'en', 'tw']) {
  const context = recordContext(lang);
  baseline.rows.forEach((row, i) => assert.equal(context.wikiRecRowText(row), baseline.out[lang][i], `${lang} row ${i}: ${JSON.stringify(row)}`));
 }
});

test('run record: the new list formatting applies to accepted_truncations only', () => {
 const context = recordContext('zh');
 assert.equal(context.wikiRecRowText({value: {blockers: ['a', 'b']}}), '阻塞项 ["a","b"]', 'a string list under another key is still a JSON text');
 assert.ok(context.wikiRecRowText({value: {accepted_truncations: ['甲', '乙']}}).includes('1. 甲 2. 乙'));
 assert.ok(context.wikiRecRowText({value: {recent_complete: 'other text'}}).endsWith('other text'));
});
