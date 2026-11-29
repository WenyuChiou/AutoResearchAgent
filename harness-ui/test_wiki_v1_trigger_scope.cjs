// Static scan (review P0): every function that uses the name `trigger`, or calls v1WriteGuard, must have `trigger`
// defined where it is used: a parameter (plain, with defaults, destructured) of a function around the use, or a
// const/let/var whose block contains the use. A missing definition is a ReferenceError at the moment of the request: the
// click then looks like "result not confirmed" and sends nothing (wikiChatDecline in b9d84724). The scanner and its
// limits are in v1_scan_util.cjs. A declaration inside an `if` block does not cover a use after the block.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const {strip, undefinedTriggers} = require('./v1_scan_util.cjs');

const here = __dirname;
const FILES = [
 ...fs.readdirSync(here).filter(n => /^(wiki-.*|v9-.*)\.js$/.test(n)),
 ...fs.readdirSync(path.join(here, 'renderer/src')).filter(n => n.endsWith('.js')).map(n => 'renderer/src/' + n),
 'stage2_display.js'
];

test('every function that uses `trigger` or calls v1WriteGuard defines trigger (review P0)', () => {
 const problems = [];
 let users = 0;
 for (const file of FILES) {
  const src = fs.readFileSync(path.join(here, file), 'utf8');
  users += (strip(src).match(/(^|[^\w$.])trigger\b(?!\s*:)/g) || []).length;
  for (const p of undefinedTriggers(src)) problems.push(`${file}: ${p}`);
 }
 assert.deepEqual(problems, [], 'trigger is used where it is not defined:\n' + problems.join('\n'));
 assert.ok(users >= 30, 'the scan sees the real uses (' + users + ')');
});

test('the scan finds the b9d84724 bug and accepts every legal way to define trigger', () => {
 const broken = "async function wikiChatDecline(app, turnId) {\n const ctl = wikiChatCtl(app);\n if (!ctl) return;\n try {\n  await wikiChatPost('answer', {a: 1}, trigger);\n } catch (e) { wikiChatFail(app, e, 'x'); }\n}\n";
 assert.equal(undefinedTriggers(broken).length, 1, 'a missing definition is found');
 const fixed = broken.replace('const ctl', "const trigger = (typeof v1Trigger === 'function' ? v1Trigger() : null);\n const ctl");
 assert.deepEqual(undefinedTriggers(fixed), []);
 assert.deepEqual(undefinedTriggers("async function post(route, body, trigger) {\n v1WriteGuard('x', trigger);\n}\n"), [], 'a parameter counts');
 assert.deepEqual(undefinedTriggers("async function outer() {\n const trigger = null;\n const go = async () => { await post('a', {}, trigger); };\n await go();\n}\n"), [], 'a definition in an outer function counts');
 assert.equal(undefinedTriggers("async function a() {\n const trigger = 1;\n}\nasync function b() {\n await post('a', {}, trigger);\n}\n").length, 1, 'a definition in another function does not');
 assert.equal(undefinedTriggers("function f() {\n v1WriteGuard('x');\n}\n").length, 1, 'a guard call without a definition is found');
 assert.deepEqual(undefinedTriggers("// trigger is described here\nconst text = 'trigger';\nconst t = `a trigger ${1}`;\nfunction g() { return /trigger/.test('x'); }\n"), [], 'comments, strings and regexes do not count');
});

test('scan blind spots from the review: a declaration inside an if block, defaults with calls, destructured parameters', () => {
 assert.equal(undefinedTriggers("async function f(x) {\n if (x) {\n  const trigger = 1;\n  await post('a', {}, trigger);\n }\n await post('b', {}, trigger);\n}\n").length, 1,
  'a use after the block that declares it is found, the use inside it is not');
 assert.deepEqual(undefinedTriggers("async function f(x) {\n if (x) {\n  const trigger = 1;\n  await post('a', {}, trigger);\n }\n}\n"), []);
 assert.deepEqual(undefinedTriggers("function f(a = g(1, (2)), trigger) {\n v1WriteGuard('x', trigger);\n}\n"), [], 'a default with a call does not hide the parameter');
 assert.deepEqual(undefinedTriggers("async function f({a, trigger}, [b]) {\n await post(a, b, trigger);\n}\n"), [], 'a destructured parameter');
 assert.deepEqual(undefinedTriggers("const h = (a = g(), trigger) => {\n post(a, {}, trigger);\n};\n"), [], 'an arrow with a default');
 assert.deepEqual(undefinedTriggers("function f() {\n const {x, trigger} = ctx();\n post(x, {}, trigger);\n}\n"), [], 'a destructuring declaration');
});
