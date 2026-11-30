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

// Backend facts behind the wording (each sentence on the page is read from these lines):
//  - adopt writes the model's screening decision as an agent DecisionEvent: project_agent_analysis.py:298-309, decision value
//    include/exclude/pending from project_analysis_events.py:244-252 and project_semantic_analysis.py:126,179-181
//  - adopt writes the model's claims into the ledger: project_agent_analysis.py:310-320, project_analysis_events.py:195-222
//  - the coverage gate looks only at new_decision, not at who wrote it: stage1_coverage/policy.py:7-18; blocker :171-173
//  - agent-marked, not human reviewed, no scientific acceptance: project_agent_analysis.py:349-352
//  - reviews a person must still do: project_stage1_run_continuation.py:320-324
const FORBIDDEN = {
 zh: [/未确认/, /不会替你把论文判为纳入/, /没有看到建证据主张/, /只生成代理观察/],
 en: [/not confirmed/i, /never marks a paper as included/i, /no step that creates evidence claims/i]};

test('the coverage panel states the four things adoption does, in plain facts', () => {
 const {h} = setup();
 const html = card(h), text = strip(html);
 assert.match(html, /data-wsg-coverage/);
 const effects = strip(html.match(/<ol data-wsg-adoption-effects>[\s\S]*?<\/ol>/)[0]);
 assert.match(effects, /代理筛选决定/, '(1) a screening decision is written');
 assert.match(effects, /纳入、排除或待定/);
 assert.match(effects, /证据主张写进账本/, '(2) the claims go into the ledger');
 assert.match(effects, /计入覆盖门/, '(3) it counts toward the coverage gate');
 assert.match(effects, /不区分人和代理/);
 // stage1_ledger/handoff.py:43-56 (Stage 2 paper list = newest include, person or agent) and :108 (stop-sufficient)
 assert.match(effects, /交给 Stage 2 的论文清单/, '(3b) an agent include enters the Stage 2 paper list');
 assert.match(effects, /标为代理产生，不算你本人已审/, '(4) agent-marked, not reviewed by the person');
 assert.match(text, /内容 Core 审阅、同版本 Wiki 审阅、正式的 Stage 1 到 Stage 2 放行/);
 assert.match(text, /整个队列会停/);
 assert.match(text, /先建课题，再写同意书，再重启/);
 for (const bad of FORBIDDEN.zh) assert.doesNotMatch(text, bad);
});

test('the opt-in note and the confirm step say the same four facts, with no hedging', async () => {
 const {h, form} = setup();
 form.ops = ['agent-adoption', 'analyze-full-paper', 'records'];
 const note = strip(card(h).match(/<small class="ws-op-note"[\s\S]*?<\/small>/)[0]);
 assert.match(note, /代理筛选决定和证据主张/);
 await h.run('wsgSubmit()');
 const line = strip(card(h).match(/<p class="ws-blocked"[^>]*data-wsg-adoption-line>[\s\S]*?<\/p>/)[0]);
 assert.match(line, /代理筛选决定/);
 assert.match(line, /证据主张写进账本/);
 assert.match(line, /计入覆盖门/);
 assert.match(line, /标为代理产生，不算你本人已审/);
 for (const bad of FORBIDDEN.zh) assert.doesNotMatch(line + note, bad);
});

test('en and tw carry the same facts and none of the old wording', async () => {
 const wants = {en: [/agent screening decision/, /into the ledger/, /count toward the coverage gate/, /does not tell people and agents apart/, /marked as agent-produced/, /list handed to Stage 2/],
  tw: [/代理篩選決定/, /寫進帳本/, /計入覆蓋門/, /不區分人和代理/, /標為代理產生，不算你本人已審/, /交給 Stage 2 的論文清單/]};
 for (const lang of ['en', 'tw']) {
  const {h, form} = setup(lang);
  form.ops = ['agent-adoption', 'analyze-full-paper'];
  await h.run('wsgSubmit()');
  const text = strip(card(h));
  for (const want of wants[lang]) assert.match(text, want, lang);
  for (const bad of FORBIDDEN.zh) assert.doesNotMatch(text, bad, lang);
  for (const bad of FORBIDDEN.en) assert.doesNotMatch(text, bad, lang);
  if (lang === 'tw') { assert.match(text, /預設不勾/); assert.doesNotMatch(text, /原本不勾/); }
 }
});

test('after the permit is created the adoption box is back to unticked', async () => {
 const {h, fetches, form} = setup();
 form.ops = [...OFF_BY_DEFAULT, 'agent-adoption'];
 await h.run('wsgSubmit()'); form.grantConfirmingAt = 0; await h.run('wsgSubmit()');
 assert.equal(fetches.length, 1);
 assert.ok(fetches[0].body.operations.includes('agent-adoption'));
 assert.equal(form.ops, null, 'the ticked list is dropped');
 assert.ok(!Array.from(h.run('wsgSelectedOps(rt.overview.project)')).includes('agent-adoption'));
 assert.doesNotMatch(card(h).match(/<input type="checkbox" data-wsg-op="agent-adoption"[^>]*>/)[0], /checked/);
});

test('while the confirm step is open the original create button is off and only the step button can send', async () => {
 const {h, form} = setup();
 const buttons = html => [...html.matchAll(/<button[^>]*data-wsg-submit[^>]*>/g)].map(m => m[0]);
 form.ops = ['agent-adoption', 'analyze-full-paper'];
 assert.equal(buttons(card(h)).length, 1);
 assert.doesNotMatch(buttons(card(h))[0], /disabled/);
 await h.run('wsgSubmit()');
 form.grantConfirmingAt = 0; // the half second is over
 const open = buttons(card(h));
 assert.equal(open.length, 2);
 const [original, final] = open;
 assert.doesNotMatch(original, /data-wsg-final/);
 assert.match(original, /disabled/, 'the original button is disabled');
 assert.match(final, /data-wsg-final/);
 assert.doesNotMatch(final, /disabled/, 'the step button is enabled');
 assert.match(h.run('wsgMainGate(rt.wsg.value, rt.overview.project)'), /确认步骤/);
 await h.click({'data-wsg-grant-cancel': ''});
 assert.doesNotMatch(buttons(card(h))[0], /disabled/, 'closing the step gives the original button back');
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

// review-601 P3-6: the confirm step repeats this permit's own limits next to the button (seconds and actions as they will be sent).
test('the confirm step names this permit\'s seconds and actions limits (zh, en, tw)', async () => {
 const want = {zh: /最长 77 秒.*最多 50 个动作/, en: /at most 77 seconds.*at most 50 actions/, tw: /最長 77 秒.*最多 50 個動作/};
 for (const lang of ['zh', 'en', 'tw']) {
  const {h, form} = setup(lang);
  form.ops = [...OFF_BY_DEFAULT, 'agent-adoption'];
  form.seconds = '77';
  await h.run('wsgSubmit()');
  const step = card(h).match(/<div class="ws-consent-step" data-wsg-grant-confirm-step[\s\S]*?<\/div><\/div>/)[0];
  assert.match(strip(step), want[lang], lang);
  assert.match(step, /data-wsg-step-limits/);
 }
});
