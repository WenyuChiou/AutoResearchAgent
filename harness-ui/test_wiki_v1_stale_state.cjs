// Stale ledger state (gap 10): the page held an old ledger hash, the service answered 409 stage1-library-ledger-state-stale
// to the screening reads and the page showed nothing. Reads now re-read the overview once and ask again once; a second 409 is
// shown where the result would be, with a refresh button; a write is never sent a second time. The page's own code runs
// against a fake service (v1_feedback_harness.cjs); no network.
'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const {build, sha} = require('./v1_feedback_harness.cjs');

const STALE = 'stage1-library-ledger-state-stale';
const paperButton = (h, index) => h.control({'data-real-paper': String(index)});
const urls = h => h.fetchLog.map(call => `${call.method} ${call.url.replace('/api/projects/p/', '')}`);
const hashOf = url => url.match(/\/(?:screening|screening-detail)\/1\/([a-f0-9]{64})/)?.[1];

async function loaded(options) {
 const h = build(options);
 await h.run('liveRefresh')('p');
 h.fetchLog.length = 0;
 assert.equal(h.rt.overview.stage1.ledger.state_sha256, sha('a'), 'the page starts on the first ledger hash');
 assert.equal(h.rt.library.rows.length, 2);
 return h;
}

test('a read that meets a stale ledger hash re-reads the state once and succeeds (paper detail)', async () => {
 const h = await loaded();
 h.server.ledger = sha('e'); // somebody else wrote: the hash the page holds is now old
 await h.click(paperButton(h, 0));
 await h.settle();
 const calls = urls(h);
 assert.match(calls[0], /^GET stage1\/screening-detail\//, 'the first try uses the hash the page holds');
 assert.equal(hashOf(h.fetchLog[0].url), sha('a'));
 assert.ok(calls.includes('GET overview'), 'the state is read again: ' + calls.join(' | '));
 const second = h.fetchLog.filter(call => call.url.includes('screening-detail')).at(-1);
 assert.equal(hashOf(second.url), sha('e'), 'the second try carries the new hash');
 assert.equal(h.fetchLog.filter(call => call.url.includes('screening-detail')).length, 2, 'exactly one retry');
 assert.ok(h.rt.paperDetail, 'the paper record arrived');
 assert.equal(h.rt.paperDetail.row.work_id, 'w1');
 assert.ok(!h.rt.paperError, 'no error is left on the page');
 assert.equal(h.rt.paperLoading, null);
 assert.equal(h.rt.overview.stage1.ledger.state_sha256, sha('e'), 'and the page now holds the new hash');
});

test('a second 409 stops after one retry and is shown where the paper would be, with a refresh button', async () => {
 const h = await loaded();
 h.server.override = url => url.includes('screening-detail') ? {status: 409, body: {error: STALE}} : undefined;
 await h.click(paperButton(h, 1));
 await h.settle();
 assert.equal(h.fetchLog.filter(call => call.url.includes('screening-detail')).length, 2, 'asked twice, not more');
 assert.equal(h.rt.paperDetail, null);
 assert.equal(h.rt.paperError.code, STALE);
 assert.equal(h.rt.paperError.afterRetry, true);
 assert.equal(h.rt.paperLoading, null, 'the loading note is gone');
 for (const [lang, say] of [['zh', /仍然对不上.*刷新进度/s], ['en', /still do not match.*Refresh progress/s], ['tw', /仍然對不上.*重新整理進度/s]]) {
  h.app.lang = lang;
  const html = h.context.wsReadError(h.rt.paperError);
  assert.match(html, say, lang);
  assert.match(html, /data-live-action="refresh"/, lang + ': a refresh button');
  assert.match(html, new RegExp('<code>' + STALE + '</code>'), lang + ': the raw code is in the technical details');
  assert.doesNotMatch(html, /⁠/, lang + ': no untranslated fallback text');
  if (lang === 'en') assert.doesNotMatch(html, /[一-鿿]/, 'en has no Chinese in the visible text');
 }
});

test('the screening list read after a refresh also retries once, and shows a second failure', async () => {
 const h = build();
 // The overview says hash a, but by the time the list is read the service is on hash f: 409, read the state again, list under f.
 let overviews = 0;
 h.server.override = url => {
  if (!url.endsWith('/overview')) return undefined;
  overviews++;
  if (overviews > 1) return undefined;
  const body = h.server.overviewBody();
  h.server.ledger = sha('f'); // the ledger moves on right after the page read it
  body.stage1.ledger.state_sha256 = sha('a');
  return {status: 200, body};
 };
 await h.run('liveRefresh')('p');
 assert.equal(h.rt.library?.rows.length, 2, 'the list arrived after the retry');
 assert.equal(h.rt.libraryError, null);
 assert.equal(h.rt.overview.stage1.ledger.state_sha256, sha('f'));
 assert.equal(overviews, 2, 'the overview was read twice: the page read, then the retry read');
 // Always stale: one retry, then the reason is kept for the page.
 const g = build();
 g.server.override = url => /\/stage1\/screening\/1\//.test(url) ? {status: 409, body: {error: STALE}} : undefined;
 await g.run('liveRefresh')('p');
 assert.equal(g.fetchLog.filter(call => /\/stage1\/screening\/1\//.test(call.url)).length, 2);
 assert.equal(g.rt.library, null);
 assert.equal(g.rt.libraryError.code, STALE);
 assert.equal(g.rt.libraryError.afterRetry, true);
 assert.match(g.context.wsReadError(g.rt.libraryError), /data-ws-read-error/);
});

// Guard test: on 07ca188d it is red only because rt.act does not exist. The one-POST and the re-read after the refusal already held there;
// what this batch adds, and what only the act assertions below pin, is the plain text and the record.
test('a write that meets a stale state is not sent again: the state is read, the person is told to confirm and click again', async () => {
 const h = await loaded();
 h.server.ledger = sha('e'); // changed elsewhere after the page read it
 h.rt.paperDetail = {row: {work_id: 'w1'}, binding: {ledger_state_sha256: sha('a')}, project_ref: 'p', input_version: 1, brief_sha256: sha('b')};
 h.documentStub.querySelector = selector => selector === '[data-v7-screen]' ? {value: 'include'} : selector === '[data-v7-screen-note]' ? {value: 'because'} : null;
 const button = h.control({'data-v1-write': '', 'data-v7-workflow': 'screen', 'data-ws-needs-screen': ''});
 await h.click(button);
 await h.settle();
 const posts = h.fetchLog.filter(call => call.method === 'POST');
 assert.equal(posts.length, 1, 'one POST only: the stale write is not resent');
 assert.equal(posts[0].body.ledger_state_sha256, sha('a'));
 assert.ok(urls(h).slice(urls(h).indexOf('POST stage1/screen')).includes('GET overview'), 'the state is read again after the refusal');
 assert.equal(h.rt.overview.stage1.ledger.state_sha256, sha('e'), 'the page now holds the new hash');
 assert.equal(h.rt.act.state, 'fail');
 assert.equal(h.rt.act.code, 'stage1-ledger-state-stale', 'writes are answered with the write code');
 assert.equal(h.server.papers[0].status, 'not-screened', 'nothing was saved');
 const slot = h.context.wsBtn('x', 'data-v7-workflow="screen"', '');
 assert.match(slot, /没有保存，也没有自动重发/);
 assert.match(slot, /确认后再点一次/);
 h.app.lang = 'en';
 assert.match(h.context.wsBtn('x', 'data-v7-workflow="screen"', ''), /Nothing was saved and nothing was resent automatically[\s\S]*click once more/);
 // Clicking again, with the new hash, goes through.
 // the old record is never kept: the selected paper is read again under the new hash (test_wiki_v1_refresh_after_write.cjs)
 assert.equal(h.rt.paperDetail?.binding.ledger_state_sha256 ?? sha('e'), sha('e'), 'no paper record under the old hash');
 h.rt.paperDetail = {row: {work_id: 'w1'}, binding: {ledger_state_sha256: sha('e')}, project_ref: 'p', input_version: 1, brief_sha256: sha('b')};
 await h.click(button);
 await h.settle();
 assert.equal(h.fetchLog.filter(call => call.method === 'POST').length, 2);
 assert.equal(h.server.papers[0].status, 'include');
});

// Guard test: the re-read after a write already existed (livePost finally). On 07ca188d it is red only because rt.act does not exist.
test('after a write the page reads the state again, so the next request carries the new hash', async () => {
 const h = await loaded();
 h.rt.paperDetail = {row: {work_id: 'w1'}, binding: {ledger_state_sha256: sha('a')}, project_ref: 'p', input_version: 1, brief_sha256: sha('b')};
 h.documentStub.querySelector = selector => selector === '[data-v7-screen]' ? {value: 'exclude'} : selector === '[data-v7-screen-note]' ? {value: 'off topic'} : null;
 await h.click(h.control({'data-v1-write': '', 'data-v7-workflow': 'screen'}));
 await h.settle();
 const list = urls(h);
 const post = list.indexOf('POST stage1/screen');
 assert.ok(post >= 0 && list.slice(post).includes('GET overview'), 'overview is read after the write: ' + list.join(' | '));
 assert.equal(hashOf(h.fetchLog.filter(call => /\/stage1\/screening\/1\//.test(call.url)).at(-1).url), sha('d'), 'the list is read under the hash the write produced');
 assert.equal(h.rt.overview.stage1.ledger.state_sha256, sha('d'));
 assert.equal(h.rt.act.state, 'done');
});
