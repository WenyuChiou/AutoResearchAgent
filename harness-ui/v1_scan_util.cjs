// Small source scanner shared by the static Wiki V1 checks (test_wiki_v1_trigger_scope.cjs, test_wiki_v1_request_snapshot.cjs).
// Nothing is parsed with a library (the repository has none and CI installs none): the source is cut into code, strings,
// template text and comments by a tokenizer, and functions and calls are found by bracket pairs.
// Limits: a regular expression that looks like a division after an identifier is read as division; an arrow function with
// an expression body (no braces) is not its own scope, so a parameter named trigger on such an arrow is not seen (none
// exists); `trigger` as an object key (`trigger:`) and as a property (`.trigger`) is ignored.
'use strict';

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

function pair(code, open, o = '{', c = '}') { // index of the closer that matches the opener at `open`
 let depth = 0;
 for (let k = open; k < code.length; k++) { if (code[k] === o) depth++; else if (code[k] === c) { depth--; if (!depth) return k; } }
 return -1;
}
function pairBack(code, close, o = '(', c = ')') { // index of the opener that matches the closer at `close`
 let depth = 0;
 for (let k = close; k >= 0; k--) { if (code[k] === c) depth++; else if (code[k] === o) { depth--; if (!depth) return k; } }
 return -1;
}

// Functions with a brace body: declarations, function expressions, arrows with a body, shorthand methods. The parameter
// list is cut out with a bracket pair, so defaults with calls, `(a = f(1), trigger)`, and destructuring are read whole.
function functionsOf(code) {
 const fns = [];
 const seen = new Set();
 const add = (paramsText, open, pFrom) => {
  if (seen.has(open)) return;
  const close = pair(code, open);
  if (close > 0) { seen.add(open); fns.push({open, close, params: paramsText, pFrom}); }
 };
 const afterParams = at => { const m = /^\s*\{/.exec(code.slice(at)); return m ? at + m[0].length - 1 : -1; };
 for (const m of code.matchAll(/\bfunction\b\s*\*?\s*[\w$]*\s*\(/g)) {
  const open = m.index + m[0].length - 1, close = pair(code, open, '(', ')');
  if (close < 0) continue;
  const body = afterParams(close + 1);
  if (body > 0) add(code.slice(open + 1, close), body, open + 1);
 }
 for (const m of code.matchAll(/=>\s*\{/g)) {
  let k = m.index - 1;
  while (k >= 0 && /\s/.test(code[k])) k--;
  let params, pFrom;
  if (code[k] === ')') { const o = pairBack(code, k); params = o >= 0 ? code.slice(o + 1, k) : ''; pFrom = o + 1; }
  else { const e = k + 1; while (k >= 0 && /[\w$]/.test(code[k])) k--; params = code.slice(k + 1, e); pFrom = k + 1; }
  add(params, m.index + m[0].length - 1, pFrom);
 }
 const KEYWORDS = new Set(['if', 'for', 'while', 'switch', 'catch', 'with', 'return', 'function', 'else', 'do', 'try', 'typeof']);
 for (const m of code.matchAll(/(?:^|[\s,{;}])(?:async\s+)?([\w$]+)\s*\(/gm)) {
  if (KEYWORDS.has(m[1])) continue;
  const open = m.index + m[0].length - 1, close = pair(code, open, '(', ')');
  if (close < 0) continue;
  if (/\bfunction\s*\*?\s*$/.test(code.slice(0, m.index + m[0].indexOf(m[1])))) continue; // a declaration, already found
  const body = afterParams(close + 1);
  if (body > 0) add(code.slice(open + 1, close), body, open + 1);
 }
 return fns;
}

// All {...} blocks: where a const/let/var is visible.
function blocksOf(code) {
 const blocks = [], stack = [];
 for (let k = 0; k < code.length; k++) {
  if (code[k] === '{') stack.push(k);
  else if (code[k] === '}' && stack.length) blocks.push({open: stack.pop(), close: k});
 }
 return blocks;
}

// Uses of `trigger` (and calls of v1WriteGuard) that no definition covers. A definition covers a use when it is a
// parameter of a function around the use, or a const/let/var whose block (the innermost { } around the declaration, or the
// whole file) contains the use and which comes before it. So a declaration inside an `if` block does not cover a use
// after that block.
function undefinedTriggers(src) {
 const code = strip(src);
 const fns = functionsOf(code);
 const blocks = blocksOf(code);
 const scopes = []; // ranges where `trigger` is defined
 for (const f of fns) if (/(^|[^\w$.])trigger\b/.test(f.params || '')) scopes.push({from: f.open, to: f.close, why: 'parameter'});
 for (const m of code.matchAll(/\b(?:const|let|var)\s+(?:trigger\b|\{[^}]*\btrigger\b[^}]*\}|\[[^\]]*\btrigger\b[^\]]*\])/g)) {
  const inner = blocks.filter(b => b.open < m.index && m.index < b.close).sort((a, b) => b.open - a.open)[0];
  scopes.push({from: m.index, to: inner ? inner.close : code.length, why: 'declaration'});
 }
 const covered = at => scopes.some(s => s.from <= at && at <= s.to);
 const problems = [];
 const lineOf = at => code.slice(0, at).split('\n').length;
 for (const m of code.matchAll(/(^|[^\w$.])trigger\b(?!\s*:)/g)) {
  const at = m.index + m[1].length;
  if (fns.some(f => f.pFrom <= at && at < f.open)) continue; // inside the parameter list of a function (plain, default or destructured)
  if (/\b(?:const|let|var)\s+$/.test(code.slice(Math.max(0, at - 12), at))) continue; // the declaration itself
  if (/[,{]\s*$/.test(code.slice(Math.max(0, at - 3), at)) && /^\s*[,}]/.test(code.slice(at + 7))) { /* destructuring name inside a declaration */ if (covered(at)) continue; }
  if (!covered(at)) problems.push(`use of \`trigger\` at line ${lineOf(at)}`);
 }
 for (const m of code.matchAll(/(^|[^\w$.])v1WriteGuard\s*\(/g)) {
  const at = m.index + m[1].length;
  if (/function\s+v1WriteGuard\b/.test(code.slice(Math.max(0, at - 10), at + 20))) continue;
  if (!covered(at)) problems.push(`call of v1WriteGuard at line ${lineOf(at)}`);
 }
 return problems;
}

// Call sites of the given function names: [{callee, line, args:[original text of each argument]}]. Arguments are split at
// the top-level commas of the stripped code and read back from the original text.
function callsOf(src, callees) {
 const code = strip(src);
 const out = [];
 const re = new RegExp('(^|[^\\w$.])(' + callees.join('|') + ')\\s*\\(', 'g');
 for (const m of code.matchAll(re)) {
  const open = m.index + m[0].length - 1;
  if (/\b(?:async\s+)?function\s*\*?\s*$/.test(code.slice(Math.max(0, m.index - 20), m.index + m[1].length))) continue; // a definition
  const close = pair(code, open, '(', ')');
  if (close < 0) continue;
  const args = [];
  let depth = 0, from = open + 1;
  for (let k = open + 1; k < close; k++) {
   const c = code[k];
   if ('([{'.includes(c)) depth++; else if (')]}'.includes(c)) depth--; else if (c === ',' && !depth) { args.push(src.slice(from, k).replace(/\s+/g, ' ').trim()); from = k + 1; }
  }
  const last = src.slice(from, close).replace(/\s+/g, ' ').trim();
  if (last || args.length) args.push(last);
  const before = code.slice(0, open - m[2].length);
  if (/\b(?:async\s+)?function\s*\*?\s*$/.test(before.slice(-30)) || /=\s*async\s+function\s*$/.test(before.slice(-30))) continue;
  out.push({callee: m[2], line: code.slice(0, m.index).split('\n').length, args});
 }
 return out;
}

module.exports = {strip, pair, functionsOf, blocksOf, undefinedTriggers, callsOf};
