// Third batch of the real-data feedback.
//   f.  resume the saved ledger owner (gap 8): folded, ticked, the Host page's request, "ledger too large" in words.
//   e.  the source status of a candidate row in words, the raw value kept (gap 11).
//   f2. gap 2 (labels, unfolding the reason box), gap 12 (two copies of a button), gap 1 (authorization end time).
// The page's own code runs in fake pages (v1_ops_page.cjs, v1_feedback_harness.cjs); no network.
'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const {page, project, strip, CJK, sha} = require('./v1_ops_page.cjs');
const {build, read, ROOT} = require('./v1_feedback_harness.cjs');

const OWNER = {offer_ref: 'project-query-owner-' + sha('7').slice(0, 32), offer_sha256: sha('7')};

// ---------------------------------------------------------------- f. resume the ledger owner
test('f: the owner offer appears in the query row as a folded block with a tick; without the offer nothing appears', () => {
 const h = page({stage1: {progress: {phases: []}, query_execution: {status: 'owner-reopen-required', owner_offer: OWNER, jobs: {}}, queries: []}}, {extra: {realQueryOwnerOffer: () => OWNER}});
 const html = h.run('wsQueryDetail(false)');
 assert.match(html, /<details class="ws-owner" data-ws-owner >/, 'folded');
 assert.match(strip(html), /恢复账本所有权（服务重启后需要）/);
 assert.match(html, /data-ws-owner-check/);
 const button = html.slice(html.indexOf('data-real-action="query-restore-owner"') - 80, html.indexOf('</span>', html.indexOf('data-real-action="query-restore-owner"')) + 7);
 assert.match(button, /disabled/);
 assert.match(strip(button), /请先勾选确认/);
 h.app.wikiS1.wsOwnerOk = true; h.app.wikiS1.wsOwnerRef = 'p';
 const ticked = h.run('wsQueryDetail(false)');
 assert.match(ticked, /data-ws-owner-check checked/);
 assert.doesNotMatch(ticked.slice(ticked.indexOf('data-real-action="query-restore-owner"') - 80, ticked.indexOf('data-real-action="query-restore-owner"') + 80), /disabled/);
 const none = page({stage1: {progress: {phases: []}, query_execution: {status: 'owner-reopen-required', owner_offer: null, jobs: {}}, queries: []}});
 assert.doesNotMatch(none.run('wsQueryDetail(false)'), /data-ws-owner|query-restore-owner/);
 for (const lang of ['en', 'tw']) {
  const text = page({stage1: {progress: {phases: []}, query_execution: {status: 'owner-reopen-required', owner_offer: OWNER, jobs: {}}, queries: []}}, {lang, extra: {realQueryOwnerOffer: () => OWNER}}).run('wsOwnerBlock("")');
  assert.ok(!text.includes('⁠'), lang);
  if (lang === 'en') assert.doesNotMatch(strip(text), CJK);
 }
});

test('f: the in-flight note points at the control when the service offers it, and says the backend is needed when it does not', () => {
 const overview = {stage1: {progress: {phases: []}, stage1_status: 'owner-reopen-required', query_execution: {status: 'owner-reopen-required', owner_offer: OWNER, jobs: {}}, queries: []}};
 const withOffer = page(overview, {extra: {realQueryOwnerOffer: () => OWNER}});
 assert.match(strip(withOffer.run('wsInflightNote()')), /展开「恢复账本所有权」，勾选确认后点「恢复已保存运行」/);
 const without = page(overview);
 assert.match(strip(without.run('wsInflightNote()')), /服务没有给出恢复提议（owner_offer），需要后台处理/);
});

test('f: the request is the one the Host page sends, and input-file-bound is explained as a ledger that is too large', async () => {
 const h = build();
 await h.run('liveRefresh')('p');
 const stage1 = h.rt.overview.stage1, project = h.rt.overview.project;
 Object.assign(stage1, {project_ref: 'p', revision: 1, input_version: 1});
 stage1.progress = {binding: {project_ref: 'p', revision: 1, input_version: 1, brief_sha256: project.brief_sha256}, next_action: {phase_id: 'query', reason: 'owner-reopen-required'}};
 stage1.query_execution = {status: 'owner-reopen-required', owner_offer: OWNER, jobs: {}};
 h.fetchLog.length = 0;
 h.server.override = (url, init) => url.endsWith('/stage1/query-restore-owner') && init.method === 'POST' ? {status: 500, body: {error: 'input-file-bound'}} : undefined;
 await h.click(h.control({'data-v1-write': '', 'data-real-action': 'query-restore-owner'}));
 await h.settle();
 const post = h.fetchLog.find(call => call.method === 'POST');
 assert.ok(post, 'a POST was sent');
 assert.equal(post.url, '/api/projects/p/stage1/query-restore-owner');
 // projects.js queryAction: identity() + offer_ref + offer_sha256 + confirmed:true (the key is the page's action key)
 assert.deepEqual(Object.keys(post.body).sort(), ['brief_sha256', 'confirmed', 'input_version', 'key', 'offer_ref', 'offer_sha256', 'revision']);
 assert.equal(post.body.offer_ref, OWNER.offer_ref);
 assert.equal(post.body.offer_sha256, OWNER.offer_sha256);
 assert.equal(post.body.confirmed, true);
 assert.equal(h.rt.act.state, 'fail');
 assert.equal(h.rt.act.code, 'input-file-bound');
 const text = strip(h.context.wsActText(h.rt.act));
 assert.match(text, /账本太大（超过 64 MiB），后台目前不能恢复所有权，需要后台修复/);
 h.app.lang = 'en';
 assert.match(strip(h.context.wsActText(h.rt.act)), /ledger is too large \(over 64 MiB\)/);
});

// ---------------------------------------------------------------- e. source status in words
const sourceValues = {
 'not-acquired': /还没取源/, 'saved-import-bytes-recorded': /已保存来源（含原文字节）/, 'saved-import-intent-recorded': /已记录导入，原文字节还没保存/, pending: /取源进行中/,
 available: /已取到可读来源/, rate_limited: /限流（429）/, not_found: /不存在（404 或 410）/, http_error: /来源网站返回了错误/, network_error: /网络没连上/, parse_error: /解析失败/
};
for (const [value, say] of Object.entries(sourceValues)) {
 test(`e: source status ${value} is said in words and the raw value is kept`, () => {
  const h = page();
  const cell = h.run(`wsSourceStatusCell(${JSON.stringify(value)})`);
  assert.match(strip(cell), say);
  assert.doesNotMatch(strip(cell), /服务给了原因代码/);
  assert.ok(cell.includes(`<summary>原值</summary><code>${value}</code>`), 'the raw value is in the details');
  for (const lang of ['en', 'tw']) {
   const other = page({}, {lang}).run(`wsSourceStatusCell(${JSON.stringify(value)})`);
   assert.ok(!other.includes('⁠'), `${lang}: translated`);
   if (lang === 'en') assert.doesNotMatch(strip(other).replace(value, ''), CJK);
  }
 });
}
test('e: the candidate table uses the words; an unknown value still falls back to the generic text with its raw value', () => {
 const h = page({stage1: {progress: {phases: []}, queries: []}});
 h.rt.library = {total: 2, rows: [{index: 0, work_id: 'w1', title: 'One', year: 2026, source_status: 'not-acquired', screening_status: 'not-screened'}, {index: 1, work_id: 'w2', title: 'Two', year: 2026, source_status: 'some-new-code', screening_status: 'include'}]};
 const html = h.run('wsCandidatePanel()');
 assert.match(strip(html), /还没取源/);
 assert.ok(html.includes('<code>some-new-code</code>'));
 assert.doesNotMatch(strip(html).replace(/some-new-code/g, ''), /服务给了原因代码（原值在旁边的「原值」里）.*服务给了原因代码（原值在旁边的「原值」里）/, 'the known row no longer says "reason code"');
});

// ---------------------------------------------------------------- f2 gap 12: two copies of a button
const fakeNode = (attrs, {hidden = false, children = [], inLegacy = false} = {}) => {
 const node = {attrs: {...attrs}, hidden, children, inLegacy,
  hasAttribute: n => Object.hasOwn(node.attrs, n), getAttribute: n => node.attrs[n], removeAttribute: n => { delete node.attrs[n]; }, setAttribute: (n, v) => { node.attrs[n] = String(v); },
  matches: selector => selector.split(',').some(part => { const m = part.trim().match(/^\[([\w-]+)\]$/); return m && Object.hasOwn(node.attrs, m[1]); }),
  closest: selector => selector === '.lp-operations' && node.inLegacy ? node : selector === '[data-wiki-s1]' ? null : null,
  querySelectorAll: selector => node.children.filter(child => child.matches(selector))};
 return node;
};
test('gap 12: the hidden old copy of a control no longer carries the action name or the write mark: one control per action', () => {
 const legacy = fakeNode({}, {hidden: true, inLegacy: true, children: [
  fakeNode({'data-real-action': 'query-execute'}), fakeNode({'data-real-action': 'query-authorize'}), fakeNode({'data-v7-workflow': 'screen', 'data-v1-write': ''}), fakeNode({'data-live-action': 'refresh'})]});
 const visible = [fakeNode({'data-v1-write': '', 'data-real-action': 'query-execute'}), fakeNode({'data-v1-write': '', 'data-v7-workflow': 'screen'})];
 const root = {querySelectorAll: selector => selector === '[hidden]' ? [legacy] : []};
 const h = page();
 h.ctx.__root = root;
 h.run('wsRetireOldControls(__root)');
 const all = [...legacy.children, ...visible];
 const named = (name, value) => all.filter(node => node.attrs[name] === value);
 assert.equal(named('data-real-action', 'query-execute').length, 1, 'one execute button carries the action');
 assert.equal(named('data-real-action', 'query-execute')[0], visible[0], 'and it is the visible one');
 assert.equal(named('data-v7-workflow', 'screen').length, 1);
 assert.equal(all.filter(node => node.hasAttribute('data-v1-write')).length, 2, 'only the two visible controls are marked');
 assert.equal(legacy.children[0].attrs['data-real-action-retired'], 'query-execute', 'the old copy keeps its value under the retired name');
 // the visible page's own controls are not hidden hosts and are untouched
 assert.ok(visible.every(node => node.hasAttribute('data-v1-write')));
});
test('gap 12: the after-render pass calls it, and the old panel is where the duplicate came from', () => {
 const ops = read('wiki-stage1-ops.js');
 assert.match(ops, /wsRetireOldForms\(app\.el\);\n wsRetireOldControls\(app\.el\);/);
 assert.match(read('renderer/src/real-runtime.js'), /data-real-action="\$\{action\}" \$\{q\?\.\[key\]\?liveDisabled\(\):'disabled'\}>\$\{rx\(label\)\}/, 'the old live panel renders the same button name');
});

// ---------------------------------------------------------------- f2 gap 2: names for check boxes, unfold the reason box
test('gap 2: a check box without a readable name gets one; labelled ones are left alone; every box in the sources sits in a label', () => {
 const box = (label, aria) => { const node = {attrs: aria ? {'aria-label': aria} : {}, getAttribute: n => node.attrs[n] ?? null, setAttribute: (n, v) => { node.attrs[n] = v; }, closest: () => label === undefined ? null : {textContent: label}, parentElement: {textContent: ''}}; return node; };
 const bare = box(undefined), blank = box('  '), named = box('我确认'), aria = box(undefined, 'x');
 const h = page();
 h.ctx.__root = {querySelectorAll: () => [bare, blank, named, aria]};
 h.run('wsNameCheckboxes(__root)');
 assert.equal(bare.attrs['aria-label'], '勾选确认');
 assert.equal(blank.attrs['aria-label'], '勾选确认');
 assert.equal(named.attrs['aria-label'], undefined);
 assert.equal(aria.attrs['aria-label'], 'x');
 // static: no check box literal in the shipped sources is outside a <label>
 const files = [...fs.readdirSync(ROOT).filter(n => /^(wiki-.*|v9-.*|stage2_display)\.js$/.test(n)), ...fs.readdirSync(path.join(ROOT, 'renderer/src')).filter(n => n.endsWith('.js') && n !== 'base.js').map(n => 'renderer/src/' + n)];
 const loose = [];
 for (const file of files) {
  const src = read(file);
  for (const m of src.matchAll(/<input[^>]*type="checkbox"[^>]*>/g)) {
   const before = src.slice(Math.max(0, m.index - 400), m.index);
   if (!(before.lastIndexOf('<label') > before.lastIndexOf('</label>')) && !/aria-label/.test(m[0])) loose.push(file + ':' + src.slice(0, m.index).split('\n').length);
  }
 }
 assert.deepEqual(loose, [], 'check boxes outside a label: ' + loose.join(', '));
 assert.match(read('wiki-stage1-ops.js'), /wsRetireOldControls\(app\.el\);\n wsNameCheckboxes\(app\.el\);/);
});
test('gap 2: pressing an authorize button without a reason opens the folded card and puts the cursor in the reason box', async () => {
 const h = build();
 await h.run('liveRefresh')('p');
 h.rt.overview.stage1.query_execution = {authorization_offer: {offer_ref: 'o', offer_sha256: sha('9')}};
 const fold = {tagName: 'DETAILS', open: false, parentElement: null};
 const box = {tagName: 'TEXTAREA', parentElement: fold, focused: false, scrolled: false, focus() { this.focused = true; }, scrollIntoView() { this.scrolled = true; }};
 h.documentStub.querySelector = selector => selector === '[data-wsg-reason-words="query-authorize"]' ? box : null;
 await h.click(h.control({'data-v1-write': '', 'data-real-action': 'query-authorize'}));
 await h.settle();
 assert.equal(h.fetchLog.filter(call => call.method === 'POST').length, 0, 'nothing sent without the words');
 assert.equal(fold.open, true, 'the fold is open');
 assert.equal(box.focused, true, 'the cursor is in the box');
 assert.equal(h.rt.act.why, 'reason-required');
});

// ---------------------------------------------------------------- f2 gap 1: authorization end time
test('gap 1: the authorization end time and what is left, with a loud note when it may not last for one call', () => {
 const h = page();
 const soon = Math.floor(Date.now() / 1000) + 120, later = Math.floor(Date.now() / 1000) + 3600, past = Math.floor(Date.now() / 1000) - 5;
 const line = at => h.run(`wsExpiryLine(${JSON.stringify(at)})`);
 const ok = line(later);
 assert.match(ok, /data-ws-expiry="ok"/);
 assert.match(strip(ok), /授权到期：.*，还剩 59 分|授权到期：.*，还剩 1 小时/);
 assert.doesNotMatch(ok, /不够一次调用/);
 const low = line(soon);
 assert.match(low, /data-ws-expiry="low"/);
 assert.match(strip(low), /时间可能不够 剩余时间可能不够一次调用跑完（少于 5 分钟）/);
 assert.match(line(past), /data-ws-expiry="expired"/);
 assert.equal(line('not a time'), '', 'an unreadable field shows nothing');
 assert.equal(line(undefined), '');
 // an ISO string (model offers) works too
 assert.match(line(new Date(Date.now() + 90 * 1000).toISOString()), /data-ws-expiry="low"/);
 for (const lang of ['en', 'tw']) {
  const text = page({}, {lang}).run(`wsExpiryLine(${soon})`);
  assert.ok(!text.includes('⁠'), lang);
  if (lang === 'en') assert.doesNotMatch(strip(text), CJK);
 }
});
test('gap 1: the query card shows the end time when the service gives it, and nothing when it does not', () => {
 const soon = Math.floor(Date.now() / 1000) + 100;
 const withField = page({stage1: {progress: {phases: []}, queries: [], query_execution: {status: 'ready', jobs: {}, expires_at_unix: soon}}});
 const html = withField.run('wsQueryDetail(false)');
 assert.match(html, /data-ws-expiry="low"/);
 assert.match(html, /<section class="ws-grant" data-ws-grant="query">[\s\S]*data-ws-expiry[\s\S]*<\/section>/, 'inside the authorization card');
 const without = page({stage1: {progress: {phases: []}, queries: [], query_execution: {status: 'ready', jobs: {}}}});
 assert.doesNotMatch(without.run('wsQueryDetail(false)'), /data-ws-expiry/);
 // a model operation reads the offer's expires_at
 const model = page({}, {extra: {realModelOffers: () => [{operation: 'plan-search', available: true, expires_at: new Date(Date.now() + 60 * 1000).toISOString(), max_seconds: 600}]}});
 assert.match(model.run('wsModelExpiry("plan-search")'), /data-ws-expiry="low"/);
 assert.equal(model.run('wsModelExpiry("read-paper")'), '');
});

// ---------------------------------------------------------------- review of 17f82b9c
// g: what the saved consent is. The scope version cannot be changed after saving, so the body that goes out is pinned here.
test('g: the consent fields of the save request follow the ticks, in every combination, and a not-ticked one is sent as false', async () => {
 const grant = read('wiki-stage1-grant.js');
 for (const [search, source, limits] of [[true, true, null], [true, false, null], [false, true, null], [false, false, null], [true, true, {seconds: 0, search_calls: 0, source_reads: 0}]]) {
  const h = build();
  await h.run('liveRefresh')('p');
  h.rt.meta.run_limits = limits || {model_calls: 5, seconds: 600, search_calls: 5, source_reads: 5, rounds: 3};
  h.run(require('./v1_feedback_harness.cjs').slice(grant, 'const wsgForms', 'function wsgZero('));
  h.run(require('./v1_feedback_harness.cjs').slice(grant, 'function wsgScopeConsent()', 'function wsgFmtTime'));
  const form = h.run('wsgFormFor("p")');
  form.search = search; form.source = source;
  h.fetchLog.length = 0;
  await h.context.livePost('confirm', {x: 1});
  await h.settle();
  const post = h.fetchLog.find(call => call.url.endsWith('/confirm'));
  assert.ok(post, 'a confirm request was sent');
  const allowed = !limits;
  assert.deepEqual(JSON.parse(JSON.stringify(post.body.consent)), {external_search: search && allowed, public_source_read: source && allowed, browser_fallback: false}, `ticks ${search}/${source}${limits ? ' with zero limits' : ''}`);
  assert.equal(typeof post.body.consent.external_search, 'boolean', 'a real false, not a missing key');
  assert.equal(typeof post.body.consent.public_source_read, 'boolean');
 }
});
test('g: ticks changed between the two steps: the second press sends the new values, and the step shows them too', async () => {
 const h = page({project: project(undefined, false)});
 const form = h.run('wsgFormFor("p")');
 form.search = true; form.source = false;
 await h.click({'data-ws-confirm': 'save'});
 assert.deepEqual({...h.run('wsgScopeConsent()')}, {external_search: true, public_source_read: false, browser_fallback: false});
 form.source = true; form.search = false;   // changed after the step was opened
 assert.match(h.run('wsgConsentCard()'), /data-wsg-consent-line="external_search" data-on="false"/);
 assert.match(h.run('wsgConsentCard()'), /data-wsg-consent-line="public_source_read" data-on="true"/);
 form.confirmingAt = Date.now() - 5000;
 await h.click({'data-ws-confirm': 'save', 'data-ws-final': ''});
 assert.equal(h.posts.filter(p => p.tail === 'confirm').length, 1);
 assert.deepEqual({...h.run('wsgScopeConsent()')}, {external_search: false, public_source_read: true, browser_fallback: false}, 'what the real wrapper reads at that moment');
});
test('g: double click: the second press cannot be the saving press; it works once the step has been on screen for a moment', async () => {
 const h = page({project: project(undefined, false)});
 const form = h.run('wsgFormFor("p")');
 await h.click({'data-ws-confirm': 'save'});          // first click opens the step
 assert.equal(form.confirming, 'save');
 assert.match(strip(h.run('wsgConsentCard()')), /请先看清上面的两项，半秒后可点/);
 const early = h.run('wsgConsentCard()');
 assert.match(early.slice(early.indexOf('data-ws-final') - 120, early.indexOf('data-ws-final') + 40), /disabled/, 'the saving button is disabled at first');
 await h.click({'data-ws-confirm': 'save', 'data-ws-final': ''});   // the second click of a double click
 assert.equal(h.posts.length, 0, 'nothing was saved');
 assert.equal(form.confirming, 'save', 'the step stays open');
 form.confirmingAt = Date.now() - 700;
 const late = h.run('wsgConsentCard()');
 assert.doesNotMatch(late.slice(late.indexOf('data-ws-final') - 120, late.indexOf('data-ws-final') + 40), /disabled/);
 await h.click({'data-ws-confirm': 'save', 'data-ws-final': ''});
 assert.equal(h.posts.length, 1);
});

// P3 of the review of 17f82b9c
test('P3: a planning job is called search planning, not source fetching or reading', () => {
 const h = page({models: {calls_reserved: 0, jobs: [], active_jobs: [{status: 'running', operation: 'plan-search'}]}, stage1: {progress: {phases: []}, queries: []}});
 const found = h.run('wsInflight()');
 assert.equal(found.step, 'planning');
 assert.match(strip(h.run('wsInflightNote()')), /有一条动作还没有结果：检索规划（状态：running）/);
 const reading = page({models: {calls_reserved: 0, jobs: [], active_jobs: [{status: 'running', operation: 'read-paper'}]}, stage1: {progress: {phases: []}, queries: []}});
 assert.equal(reading.run('wsInflight()').step, 'reading');
 const next = page({stage1: {progress: {phases: [], next_action: {phase_id: 'planning', reason: 'active-action'}}, queries: []}});
 assert.equal(next.run('wsInflight()').step, 'planning');
});
test('P3: jobs in intent-recorded are part of the 10 second automatic refresh', () => {
 const runtime = read('renderer/src/runtime.js');
 const list = runtime.match(/const running=jobs\.some\(j=>\[([^\]]*)\]\.includes\(j\.status\)/)[1];
 for (const name of ['intent-recorded', 'queued', 'running', 'dispatching']) assert.ok(list.includes(`'${name}'`), name);
});
test('P3: no text says the page has no button for restoring ownership, now that it has one', () => {
 for (const file of ['wiki-stage1-ops.js', 'wiki-v1-text.js']) assert.doesNotMatch(read(file), /页面还没有这个按钮|the page has no button for/i, file);
 assert.match(read('wiki-stage1-ops.js'), /data-real-action="query-restore-owner"/);
});

// ---------------------------------------------------------------- P3 of the pre-merge review of 7ffc1640
test('P3: the restore tick is cleared once the restore succeeded, and belongs to one project', async () => {
 const h = build();
 await h.run('liveRefresh')('p');
 const stage1 = h.rt.overview.stage1, project = h.rt.overview.project;
 Object.assign(stage1, {project_ref: 'p', revision: 1, input_version: 1});
 stage1.progress = {binding: {project_ref: 'p', revision: 1, input_version: 1, brief_sha256: project.brief_sha256}};
 stage1.query_execution = {status: 'owner-reopen-required', owner_offer: OWNER, jobs: {}};
 h.app.wikiS1 = {wsOwnerOk: true, wsOwnerRef: 'p'};
 h.server.override = (url, init) => url.endsWith('/stage1/query-restore-owner') && init.method === 'POST' ? {status: 200, body: {status: 'saved', query_status: 'owner-restored-history-only'}} : undefined;
 await h.click(h.control({'data-v1-write': '', 'data-real-action': 'query-restore-owner'}));
 await h.settle();
 assert.equal(h.rt.act.state, 'done');
 assert.equal(h.app.wikiS1.wsOwnerOk, false, 'the tick is gone after the restore');
 // a failed restore keeps the tick (the person may retry), and another project never inherits it
 const g = page({stage1: {progress: {phases: []}, query_execution: {status: 'owner-reopen-required', owner_offer: OWNER, jobs: {}}, queries: []}}, {extra: {realQueryOwnerOffer: () => OWNER}});
 g.app.wikiS1.wsOwnerOk = true; g.app.wikiS1.wsOwnerRef = 'p';
 assert.match(g.run('wsOwnerBlock("")'), /data-ws-owner-check checked/);
 g.app.wikiS1.wsOwnerRef = 'another-project';
 assert.doesNotMatch(g.run('wsOwnerBlock("")'), /data-ws-owner-check checked/);
});

test('P3: a dispatched or queued note goes away when the job has finished (nothing in flight)', () => {
 const inflight = {stage1: {progress: {phases: [], next_action: {phase_id: 'query', reason: 'active-action'}}, queries: []}};
 for (const outcome of ['dispatched', 'queued']) {
  const running = page(inflight);
  running.rt.act = {id: 'real-action=query-execute', ref: 'p', tail: 'stage1/query-execute', state: 'done', outcome};
  assert.match(running.run('wsBtn("x", "data-real-action=\\"query-execute\\"", "")'), /data-ws-act="done"/, outcome + ' is shown while the job is in flight');
  const done = page({stage1: {progress: {phases: []}, queries: [], query_execution: {status: 'completed', jobs: {}}}});
  done.rt.act = {id: 'real-action=query-execute', ref: 'p', tail: 'stage1/query-execute', state: 'done', outcome};
  assert.doesNotMatch(done.run('wsBtn("x", "data-real-action=\\"query-execute\\"", "")'), /data-ws-act|已派发|已排队/, outcome + ' is gone once the job finished');
 }
 // a saved result stays: it is a fact, not a wait
 const kept = page({stage1: {progress: {phases: []}, queries: []}});
 kept.rt.act = {id: 'real-action=query-execute', ref: 'p', tail: 'stage1/query-execute', state: 'done', outcome: 'confirmed'};
 assert.match(kept.run('wsBtn("x", "data-real-action=\\"query-execute\\"", "")'), /data-ws-act="done"/);
});

// reasons of the refusal path of query-restore-owner (project_stage1_queries.py restore_owner, reopen, _request; stage_inputs.py)
const RESTORE_CODES = {
 'input-file-bound': /账本太大（超过 64 MiB），后台目前不能恢复所有权，需要后台修复/,
 'project-query-owner-offer-differs': /恢复提议已经变了/,
 'project-query-owner-already-open': /检索所有权已经在用了/,
 'project-query-bootstrap-not-completed': /「准备查询运行」还没有完成/,
 'project-query-bootstrap-saved-observation-differs': /已保存的准备记录和这个课题对不上/,
 'project-query-bootstrap-registration-differs': /检索环境的登记和授权对不上/,
 'project-query-bootstrap-binding-differs': /执行版本或来源绑定对不上/,
 'project-query-snapshot-semantics-differ': /保存的输入和当前配置不一致/,
 'project-query-seal-expired': /检索授权已经过期/,
 'project-query-explicit-action-required': /缺少明确的确认或格式不对/,
 'stage-input-shape': /账本输入的格式不对/
};
for (const [code, say] of Object.entries(RESTORE_CODES)) {
 test(`P3: a refused restore with ${code} is explained in words, in three languages`, () => {
  const h = page();
  const act = {state: 'fail', kind: 'refused', tail: 'stage1/query-restore-owner', code};
  const text = strip(h.run(`wsActText(${JSON.stringify(act)})`));
  assert.match(text, say);
  assert.doesNotMatch(text, /原因码：/, 'a known code is not shown as a bare code');
  for (const lang of ['en', 'tw']) {
   const other = page({}, {lang}).run(`wsActText(${JSON.stringify(act)})`);
   assert.ok(!other.includes('⁠'), `${code} ${lang}: translated`);
   if (lang === 'en') assert.doesNotMatch(strip(other.replace(/<code>[^<]*<\/code>/g, '')), CJK, code);
  }
 });
}
test('P3: an unknown code of the restore path is shown as it is, in every language', () => {
 for (const lang of ['zh', 'en', 'tw']) {
  const html = page({}, {lang}).run('wsActText({state: "fail", kind: "refused", tail: "stage1/query-restore-owner", code: "some-new-restore-code"})');
  assert.ok(strip(html).includes('some-new-restore-code'), lang);
  assert.ok(!html.includes('⁠'), lang);
 }
 assert.match(strip(page().run('wsActText({state: "fail", kind: "refused", tail: "stage1/query-restore-owner", code: "some-new-restore-code"})')), /恢复没有完成。服务给的原因码：some-new-restore-code/);
});
