// Static scan (review P0): every function that uses the name `trigger`, or calls v1WriteGuard, must have `trigger`
// defined in its own scope or in a function around it (a parameter or a const/let/var in its body). A missing definition
// is a ReferenceError at the moment of the request: the click then looks like "result not confirmed" and sends nothing
// (wikiChatDecline in b9d84724). Nothing is parsed with a library (the repository has none and CI installs none): the
// source is cut into code, strings, template text and comments by a small tokenizer, and functions are found by their
// brace pairs. Limits: a regular expression that looks like a division after an identifier is read as division;
// an arrow function with an expression body (no braces) is not its own scope, so a parameter named trigger on such an
// arrow is not seen (none exists); a declaration inside a nested block counts for the whole function.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

// Blank out comments, strings, template text and regex literals (keeping ${ ... } code of templates).
function strip(src) {
 const out = src.split('');
 let i = 0;
 const blank = (from, to) => { for (let k = from; k < to; k++) if (out[k] !== '\n') out[k] = ' '; };
 const template = start => { // src[start] is the backtick; returns the index after the closing one
  let k = start + 1;
  while (k < src.length) {
   if (src[k] === '\\') { k += 2; continue; }
   if (src[k] === '`') { blank(start + 1, k); return k + 1; }
   if (src[k] === '$' && src[k + 1] === '{') { // code inside: scan with the main loop rules until the matching }
    let depth = 1, j = k + 2;
    while (j < src.length && depth) {
     const c = src[j];
     if (c === '{') depth++; else if (c === '}') { depth--; if (!depth) break; }
     else if (c === '`') { j = template(j) - 1; }
     else if (c === '"' || c === "'") { const e = quote(j); j = e - 1; }
     j++;
    }
    blank(start + 1, k); start = j; k = j + 1; continue;
   }
   k++;
  }
  return k;
 };
 const quote = start => {
  let k = start + 1;
  while (k < src.length && src[k] !== src[start] && src[k] !== '\n') { if (src[k] === '\\') k++; k++; }
  blank(start + 1, k); return k + 1;
 };
 let prev = '';
 while (i < src.length) {
  const c = src[i], d = src[i + 1];
  if (c === '/' && d === '/') { let k = i; while (k < src.length && src[k] !== '\n') k++; blank(i, k); i = k; continue; }
  if (c === '/' && d === '*') { const k = src.indexOf('*/', i + 2); const e = k < 0 ? src.length : k + 2; blank(i, e); i = e; continue; }
  if (c === '`') { i = template(i); prev = '`'; continue; }
  if (c === '"' || c === "'") { i = quote(i); prev = c; continue; }
  if (c === '/' && (/[(,=:[!&|?{};+\-*%<>~^]|^$/.test(prev) || /\b(?:return|typeof|case|in|of)\s*$/.test(src.slice(Math.max(0, i - 8), i)))) { // a regular expression literal
   let k = i + 1, cls = false;
   while (k < src.length && src[k] !== '\n') { if (src[k] === '\\') k++; else if (src[k] === '[') cls = true; else if (src[k] === ']') cls = false; else if (src[k] === '/' && !cls) break; k++; }
   if (src[k] === '/') { blank(i + 1, k); i = k + 1; prev = ')'; continue; }
  }
  if (!/\s/.test(c)) prev = c;
  i++;
 }
 return out.join('');
}

function pair(code, open) { // index of the } that closes the { at `open`
 let depth = 0;
 for (let k = open; k < code.length; k++) { if (code[k] === '{') depth++; else if (code[k] === '}') { depth--; if (!depth) return k; } }
 return -1;
}

// Functions with a brace body: declarations, function expressions, arrows with a body, shorthand methods.
function functionsOf(code) {
 const fns = [];
 const KEYWORDS = new Set(['if', 'for', 'while', 'switch', 'catch', 'with', 'return', 'function']);
 const add = (paramsText, open) => { const close = pair(code, open); if (close > 0) fns.push({open, close, params: paramsText}); };
 for (const m of code.matchAll(/\bfunction\b\s*\*?\s*[\w$]*\s*\(([^)]*)\)\s*\{/g)) add(m[1], m.index + m[0].length - 1);
 for (const m of code.matchAll(/(?:\(([^()]*)\)|([\w$]+))\s*=>\s*\{/g)) add(m[1] ?? m[2], m.index + m[0].length - 1);
 for (const m of code.matchAll(/(?:^|[\s,{;}])(?:async\s+)?([\w$]+)\s*\(([^()]*)\)\s*\{/gm)) {
  if (KEYWORDS.has(m[1])) continue;
  const before = code.slice(Math.max(0, m.index - 12), m.index + 1);
  if (/function\s*\*?\s*$/.test(code.slice(0, m.index + m[0].indexOf(m[1])))) continue; // a declaration, already found
  add(m[2], m.index + m[0].length - 1);
 }
 return fns;
}

// The offenders of one source text: uses of `trigger` (or a v1WriteGuard call) that no enclosing function defines.
function undefinedTriggers(src) {
 const code = strip(src);
 const fns = functionsOf(code);
 const innermost = at => fns.filter(f => f.open < at && at < f.close).sort((a, b) => (b.open - a.open))[0];
 const defined = new Map(); // function -> true when it defines trigger
 const defines = f => {
  if (!defined.has(f)) {
   let has = /(^|[^\w$.])trigger\b/.test(f.params || '');
   if (!has) for (const m of code.slice(f.open, f.close).matchAll(/\b(?:const|let|var)\s+trigger\b/g)) if (innermost(f.open + m.index) === f) { has = true; break; }
   defined.set(f, has);
  }
  return defined.get(f);
 };
 const problems = [];
 const check = (at, label) => {
  for (let f = innermost(at); f; f = fns.filter(g => g.open < f.open && f.close < g.close).sort((a, b) => b.open - a.open)[0]) if (defines(f)) return;
  if (!fns.some(f => f.open < at && at < f.close) && /\b(?:const|let|var)\s+trigger\b/.test(code.slice(0, at))) return; // a file-level definition
  problems.push(`${label} at line ${code.slice(0, at).split('\n').length}`);
 };
 for (const m of code.matchAll(/(^|[^\w$.])trigger\b(?!\s*:)/g)) {
  const at = m.index + m[1].length;
  const line = code.slice(code.lastIndexOf('\n', at) + 1, code.indexOf('\n', at));
  if (/\b(?:const|let|var)\s+trigger\b/.test(line.slice(0, at - (code.lastIndexOf('\n', at) + 1) + 'trigger'.length))) continue; // the declaration itself
  if (fns.some(f => at < f.open && /^trigger\b[^{};]*\)\s*(=>\s*)?$/.test(code.slice(at, f.open)))) continue; // the parameter list of a function
  check(at, 'use of `trigger`');
 }
 for (const m of code.matchAll(/(^|[^\w$.])v1WriteGuard\s*\(/g)) {
  const at = m.index + m[1].length;
  if (/function\s+v1WriteGuard\b/.test(code.slice(Math.max(0, at - 10), at + 20))) continue;
  check(at, 'call of v1WriteGuard');
 }
 return problems;
}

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
