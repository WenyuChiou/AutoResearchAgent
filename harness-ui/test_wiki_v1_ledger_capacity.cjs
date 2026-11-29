// query-ledger-capacity-exhausted: the backend refuses BEFORE sending (planned_queries.py gate "before-runner"; the row ends
// outcome "refused-known-unsent", error.code "query-ledger-capacity-exhausted"; tests/planned_query_capacity_cases.py).
// The page must say: this search was NOT sent; the ledger (the search-quota record) is near its size limit; what can be done.
'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const {build, sha} = require('./v1_feedback_harness.cjs');

const CODE = 'query-ledger-capacity-exhausted';
const QUERY = 'data-real-action="query-execute"';
const strip = html => html.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ');
async function loaded(options) {
 const h = build(options);
 await h.run('liveRefresh')('p');
 h.fetchLog.length = 0;
 h.rt.overview.stage1.query_execution = {query_offer: {offer_ref: 'o', offer_sha256: sha('9')}};
 return h;
}
const card = h => h.context.wsBtn('x', QUERY, '');
const click = h => h.click(h.control({'data-v1-write': '', 'data-real-action': 'query-execute'}));

for (const status of [409, 500]) {
 test(`a ${status} answer carrying the code is a refusal with its own words, not "result unknown"`, async () => {
  const h = await loaded();
  h.server.override = (url, init) => url.endsWith('/stage1/query-execute') && init.method === 'POST' ? {status, body: {error: CODE}} : undefined;
  await click(h); await h.settle();
  assert.equal(h.rt.act.state, 'fail');
  const text = strip(card(h));
  assert.match(text, /这次检索没有发出/);
  assert.match(text, /台账/);
  assert.match(text, /这次仍然占用了 1 次检索名额，预留的秒数也没有退还/);
  assert.match(text, /下一步：/);
  assert.doesNotMatch(text, /结果未知/);
  assert.match(card(h), new RegExp('<code>' + CODE + '</code>'));
  h.app.lang = 'en';
  assert.match(strip(card(h)), /This search was not sent/);
  assert.doesNotMatch(strip(card(h)).replace(CODE, ''), /[一-鿿]/);
  assert.match(strip(card(h)), /still used 1 search slot and the reserved seconds were not returned/);
  h.app.lang = 'tw';
  assert.match(strip(card(h)), /這次檢索沒有發出/);
  assert.match(strip(card(h)), /這次仍然占用了 1 次檢索名額，預留的秒數也沒有退還/);
 });
}

test('a 2xx body that says refused-known-unsent is "not sent", never "saved"', async () => {
 const h = await loaded();
 h.server.override = (url, init) => url.endsWith('/stage1/query-execute') && init.method === 'POST' ? {status: 200, body: {status: 'refused-known-unsent', error: {code: CODE}}} : undefined;
 await click(h); await h.settle();
 assert.equal(h.rt.act.outcome, 'unsent');
 const text = strip(card(h));
 assert.doesNotMatch(text, /已保存/);
 assert.match(text, /这次检索没有发出/);
});

test('the refusal that lands after the dispatch (history row outcome refused-known-unsent) is shown on the query step', async () => {
 const h = await loaded();
 h.rt.overview.stage1.query_execution.query_history = {history: [
  {status: 'completed', outcome: 'observed', result: {}},
  {status: 'completed', outcome: 'refused-known-unsent', error: {code: CODE, type: 'ProtocolError'}}]};
 const html = h.context.wsQueryRefusedNote();
 assert.match(html, /data-ws-query-refused/);
 assert.match(strip(html), /这次检索没有发出/);
 assert.match(html, new RegExp('<code>' + CODE + '</code>'));
 h.rt.overview.stage1.query_execution.query_history = {history: [{status: 'completed', outcome: 'observed'}]};
 assert.equal(h.context.wsQueryRefusedNote(), '');
});

test('P2-1: the red note shows only when the LAST history row is the refusal, not when a later query succeeded', async () => {
 const h = await loaded();
 const refused = {status: 'completed', outcome: 'refused-known-unsent', error: {code: CODE}};
 const ok = {status: 'completed', outcome: 'observed'};
 h.rt.overview.stage1.query_execution.query_history = {history: [refused, ok, ok]};
 assert.equal(h.context.wsQueryRefusedNote(), '');
 h.rt.overview.stage1.query_execution.query_history = {history: [ok, refused]};
 assert.match(h.context.wsQueryRefusedNote(), /data-ws-query-refused/);
});
