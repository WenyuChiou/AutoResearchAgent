// Run grant form, agent-adoption (batch reading, task 1). The backend accepts the operation with no consent flag and no
// budget check (project_stage1_run_grant.py OPERATIONS, authorize), so the page never greys it out; it is opt-in, and
// ticking it adds a confirm step. The page's own code runs in a fake page (v1_ops_page.cjs); no network.
'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const {page, strip, CJK, sha} = require('./v1_ops_page.cjs');
const {read, slice} = require('./v1_feedback_harness.cjs');

const GRANT = read('wiki-stage1-grant.js');

function setup(lang = 'zh') {
 const fetches = [];
 const fetch = async (url, init) => { fetches.push({url, init, body: init && init.body ? JSON.parse(init.body) : null}); return {ok: true, json: async () => ({expires_at: 2000000000, replayed: false})}; };
 const h = page({}, {lang, extra: {fetch, crypto: {randomUUID: () => 'k-1'}}});
 h.run(slice(GRANT, 'async function wsgSubmit()', 'const wsgPrevScopePage'));
 h.run('wsgLoad = async () => {};');
 h.rt.overview.project.plan = {manifest_sha256: sha('c')};
 h.rt.wsg = {key: null, state: 'read', value: {grant_creation: {available: true, reason: null, max_seconds: 100}, run_grant: {status: 'none'}, consent: {present: false}}};
 const form = h.run('wsgFormFor("p")');
 form.words = '我授权这一轮。'; form.confirmed = true; form.actions = '50';
 return {h, fetches, form};
}
const card = h => h.run('wsgCardHtml()');
// the fake project has both consents and non-zero budgets, so every operation except the opt-in one is on
const OFF_BY_DEFAULT = ['query', 'source', 'analyze-full-paper', 'records', 'delivery'];

test('agent-adoption is an option in the form, always selectable, never ticked by default', () => {
 const {h} = setup();
 assert.ok(h.run('WSG_OPS').some(([id]) => id === 'agent-adoption'));
 assert.equal(h.run('wsgOpsAllowed(rt.overview.project)')['agent-adoption'], '', 'no backend precondition, so no disabled reason');
 const ops = Array.from(h.run('wsgSelectedOps(rt.overview.project)'));
 assert.ok(!ops.includes('agent-adoption'), 'default is off');
 assert.ok(ops.includes('analyze-full-paper') && ops.includes('records'), 'the other defaults are unchanged');
 const html = card(h);
 const box = html.match(/<input type="checkbox" data-wsg-op="agent-adoption"[^>]*>/)[0];
 assert.doesNotMatch(box, /checked|disabled/);
 assert.match(strip(html), /放权/);
 assert.match(html, /data-wsg-op-note="agent-adoption"/);
});

test('without the consent flags and with a zero model budget the adoption box is still selectable (backend: no check)', () => {
 const {h} = setup();
 h.rt.overview.project.settings = {budgets: {model_calls: 0, seconds: 100, search_calls: 0, source_reads: 0, rounds: 1}, consent: {external_search: false, public_source_read: false}};
 assert.equal(h.run('wsgOpsAllowed(rt.overview.project)')['agent-adoption'], '');
 assert.doesNotMatch(card(h).match(/<input type="checkbox" data-wsg-op="agent-adoption"[^>]*>/)[0], /disabled/);
});

test('unticked: the request body has no agent-adoption and goes out on the first press', async () => {
 const {h, fetches} = setup();
 await h.run('wsgSubmit()');
 assert.equal(fetches.length, 1);
 const post = fetches[0];
 assert.match(post.url, /stage1-run-grant$/);
 assert.deepEqual(post.body.operations, OFF_BY_DEFAULT);
 assert.equal(post.body.confirmed, true);
 assert.equal(post.body.max_actions, 50);
 assert.equal(post.body.user_input, '我授权这一轮。');
});

test('ticked: first press only opens the step, the second sends agent-adoption, then the step closes', async () => {
 const {h, fetches, form} = setup();
 form.ops = [...OFF_BY_DEFAULT, 'agent-adoption'];
 assert.doesNotMatch(card(h), /data-wsg-grant-confirm-step/);
 await h.run('wsgSubmit()');
 assert.equal(fetches.length, 0, 'nothing is sent by the first press');
 assert.equal(form.grantConfirming, true);
 const html = card(h);
 assert.match(html, /data-wsg-grant-confirm-step/);
 const line = html.match(/<p class="ws-blocked"[^>]*data-wsg-adoption-line>[\s\S]*?<\/p>/)[0];
 assert.match(strip(line), /自动采纳阅读结果/);
 assert.match(strip(line), /不再逐篇问你/);
 assert.match(html, /data-wsg-grant-cancel/);
 await h.run('wsgSubmit()');
 assert.equal(fetches.length, 0, 'a second press within the delay (double click) is not a decision');
 form.grantConfirmingAt = 0;
 await h.run('wsgSubmit()');
 assert.equal(fetches.length, 1);
 assert.deepEqual([...fetches[0].body.operations].sort(), [...OFF_BY_DEFAULT, 'agent-adoption'].sort());
 assert.equal(form.grantConfirming, false);
 assert.doesNotMatch(card(h), /data-wsg-grant-confirm-step/);
});

test('the step can be cancelled, and changing an operation closes it', async () => {
 const {h, form} = setup();
 form.ops = ['agent-adoption', 'analyze-full-paper', 'records'];
 await h.run('wsgSubmit()');
 assert.equal(form.grantConfirming, true);
 await h.click({'data-wsg-grant-cancel': ''});
 assert.equal(form.grantConfirming, false);
 await h.run('wsgSubmit()');
 assert.equal(form.grantConfirming, true);
 const change = slice(GRANT, "document.addEventListener('change'", "document.addEventListener('click'");
 h.run('globalThis.__change = null; (function () { const document = {addEventListener: (type, fn) => { if (type === "change") globalThis.__change = fn; }};\n' + change + '\n})();');
 h.run('__change')({target: {matches: s => s === '[data-wsg-op]', dataset: {wsgOp: 'records'}, checked: false}});
 assert.equal(form.grantConfirming, false);
 assert.ok(!form.ops.includes('records'));
});

test('adoption ticked without model reading shows a reminder, not a block', async () => {
 const {h, fetches, form} = setup();
 form.ops = ['agent-adoption', 'records'];
 assert.match(card(h), /data-wsg-adoption-alone/);
 await h.run('wsgSubmit()'); form.grantConfirmingAt = 0; await h.run('wsgSubmit()');
 assert.equal(fetches.length, 1, 'the backend does not require analyze-full-paper, so the page does not block');
 form.ops = ['agent-adoption', 'records'];
 assert.match(strip(card(h)), /没有阅读结果可以采纳/);
});

test('the coverage panel says what is covered, what is still yours, and marks unknowns as 未确认', () => {
 const {h} = setup();
 const html = card(h), text = strip(html);
 assert.match(html, /data-wsg-coverage/);
 assert.match(text, /筛选决定：后台只记「待定」/);
 assert.match(text, /是否还要你逐篇筛：未确认/);
 assert.match(text, /证据主张：.*未确认/);
 assert.match(text, /内容 Core 审阅、同版本 Wiki 审阅/);
 assert.match(text, /整个队列会停/);
 assert.match(text, /先建课题，再写同意书，再重启/);
});

test('English and Traditional text exist for the new form and step, with no Chinese left in English', async () => {
 for (const lang of ['en', 'tw']) {
  const {h, form} = setup(lang);
  form.ops = ['agent-adoption', 'records'];
  await h.run('wsgSubmit()');
  h.rt.wsg.value.run_grant = {status: 'none'};
  form.words = 'x';
  const html = card(h), text = strip(html);
  assert.ok(!html.includes('⁠'), lang + ': no fallback marker, every key is in the table');
  if (lang === 'en') assert.doesNotMatch(text, CJK, 'en has no Chinese');
  assert.match(text, lang === 'en' ? /Automatic adoption of reading results/ : /自動採納閱讀結果/);
  assert.match(html, /data-wsg-grant-confirm-step/);
 }
});
