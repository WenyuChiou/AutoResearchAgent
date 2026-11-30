// Small source scanner shared by the static Wiki V1 checks (test_wiki_v1_trigger_scope.cjs, test_wiki_v1_request_snapshot.cjs).
// Nothing is parsed with a library (the repository has none and CI installs none): the source is cut into code, strings,
// template text and comments by a tokenizer, and functions and calls are found by bracket pairs.
// Limits: a regular expression that looks like a division after an identifier is read as division; an arrow function with
// an expression body (no braces) is not its own scope, so a parameter named trigger on such an arrow is not seen (none
// exists); `trigger` as an object key (`trigger:`) and as a property (`.trigger`) is ignored.
'use strict';

// Blank out comments, strings, template text and regex literals (keeping ${ ... } code of templates). With
// commentsOnly, only the comments are blanked (strings, templates and regular expressions keep their text).
function strip(src, commentsOnly = false) {
 const out = src.split('');
 let i = 0;
 const always = (from, to) => { for (let k = from; k < to; k++) if (out[k] !== '\n') out[k] = ' '; };
 const blank = commentsOnly ? () => {} : always;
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
  if (c === '/' && d === '/') { let k = i; while (k < src.length && src[k] !== '\n') k++; always(i, k); i = k; continue; }
  if (c === '/' && d === '*') { const k = src.indexOf('*/', i + 2); const e = k < 0 ? src.length : k + 2; always(i, e); i = e; continue; }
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

// Call sites of the given function names: [{callee, line, args:[original text of each argument], open, close}] (open and
// close: the offsets of the call's parentheses in src). Arguments are split at
// the top-level commas of the stripped code and read back from the original text with its comments removed (a `// ...`
// comment would otherwise swallow the rest of the argument once the whitespace is collapsed to one line).
function callsOf(src, callees) {
 const code = strip(src);
 src = strip(src, true);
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
  out.push({callee: m[2], line: code.slice(0, m.index).split('\n').length, args, open, close});
 }
 return out;
}

// The request an argument text describes, without the parts that do not change the request: spacing, comments, the names of
// temporary locals, the quote style and template-string-versus-concatenation. Literal text (regular expressions included),
// property names, object keys, called function names and the operators are kept. A name keeps its real spelling when it
// tells where the request goes or which value fills which place:
//   * a context name (CONTEXT: ref, rt, app, tail, body, path, key, credential), wherever it stands;
//   * a whole argument that is only a name, of the request call or of a call inside it: livePost(tail,body,ref),
//     projectPath(otherRef,'x'), encodeURIComponent(id), `...rest`;
//   * a field whose whole value is a name: {sha256:pin,project_ref:ref}; a shorthand key {ref}.
// Every other name is a temporary local and becomes `·`: the root of a property chain (row in row.offer.offer_ref) and a
// name inside a concatenation, template or operator expression ('stage1/expansion-'+action):
//   'stage1/x/'+p.input_version   and   `stage1/x/${proj.input_version}`   ->  `stage1/x/${·.input_version}`
//   {...liveBound(),offer_ref:row.offer.offer_ref}                         ->  {...liveBound(),offer_ref:·.offer.offer_ref}
// A `+` chain with a string literal in it is read as one string; anything else is rendered token by token. The text given
// should have no comments (callsOf removes them). Limits: renaming a kept name (a field value, a whole argument) is a change
// to register; a chain root swapped for another local (row.context.ref -> other.context.ref) and two temporary names swapped
// inside one expression (`${a}/${b}` -> `${b}/${a}`) look the same; `a.b` and `a?.b` stay different.
const KEEP = new Set(['true', 'false', 'null', 'undefined', 'this', 'typeof', 'new', 'void', 'in', 'of', 'instanceof', 'await', 'async',
 'function', 'return', 'NaN', 'Infinity', 'JSON', 'Object', 'Array', 'String', 'Number', 'Boolean', 'Math', 'Date', 'Promise', 'Error',
 'encodeURIComponent', 'decodeURIComponent', 'encodeURI', 'window', 'document', 'location', 'URLSearchParams', 'Set', 'Map', 'globalThis']);
// Names that say where a request goes or what it carries, kept wherever they stand (also inside expressions and templates).
const CONTEXT = new Set(['ref', 'rt', 'app', 'tail', 'body', 'path', 'key', 'credential']);
const KEYWORD_CALL = new Set(['if', 'for', 'while', 'switch', 'catch', 'return', 'typeof', 'await', 'function', 'void', 'new', 'in', 'of']);
const PUNCT = ['...', '===', '!==', '**=', '??=', '||=', '&&=', '?.', '==', '!=', '<=', '>=', '&&', '||', '??', '=>', '**', '++', '--', '+=', '-='];
const LOW = new Set(['?', ':', '||', '&&', '??', '===', '!==', '==', '!=', '<', '>', '<=', '>=', '=', '=>', 'in', 'instanceof', '+=', '-=']);
function tokensOf(text) {
 const out = [];
 let i = 0;
 const strUntil = q => { // a quoted string from i (the quote); returns the text with simple escapes undone
  let k = i + 1, s = '';
  while (k < text.length && text[k] !== q) { if (text[k] === '\\') { s += text[k + 1]; k += 2; } else s += text[k++]; }
  i = k + 1; return s;
 };
 const template = () => { // from i (the backtick): parts are strings and {tokens}
  const parts = [];
  let k = i + 1, s = '';
  while (k < text.length && text[k] !== '`') {
   if (text[k] === '\\') { s += text[k + 1]; k += 2; continue; }
   if (text[k] === '$' && text[k + 1] === '{') {
    let depth = 1, j = k + 2;
    while (j < text.length && depth) { // the end of ${ ... } (strings inside are skipped)
     const c = text[j];
     if (c === '{') depth++; else if (c === '}') depth--;
     else if (c === '"' || c === "'" || c === '`') { const q = c; j++; while (j < text.length && text[j] !== q) { if (text[j] === '\\') j++; j++; } }
     if (depth) j++;
    }
    parts.push(s, {tokens: tokensOf(text.slice(k + 2, j))}); s = ''; k = j + 1; continue;
   }
   s += text[k++];
  }
  parts.push(s); i = k + 1; return parts;
 };
 while (i < text.length) {
  const c = text[i];
  if (/\s/.test(c)) { i++; continue; }
  if (c === '/' && text[i + 1] === '/') { while (i < text.length && text[i] !== '\n') i++; continue; }
  if (c === '/' && text[i + 1] === '*') { const e = text.indexOf('*/', i + 2); i = e < 0 ? text.length : e + 2; continue; }
  if (c === '"' || c === "'") { out.push({t: 'str', parts: [strUntil(c)]}); continue; }
  if (c === '`') { out.push({t: 'str', parts: template()}); continue; }
  const word = /^[A-Za-z_$][\w$]*/.exec(text.slice(i));
  if (word) { out.push({t: 'id', v: word[0]}); i += word[0].length; continue; }
  const num = /^(?:0[xX][\da-fA-F]+|\d[\d_]*(?:\.\d+)?(?:[eE][+-]?\d+)?|\.\d+)/.exec(text.slice(i));
  if (num) { out.push({t: 'num', v: num[0]}); i += num[0].length; continue; }
  const last = out.at(-1);
  if (c === '/' && (!last || (last.t === 'p' && !')]'.includes(last.v)) || (last.t === 'id' && ['return', 'typeof', 'case', 'in', 'of'].includes(last.v)))) {
   let k = i + 1, cls = false; // a regular expression literal: kept as written
   while (k < text.length && text[k] !== '\n') { if (text[k] === '\\') k++; else if (text[k] === '[') cls = true; else if (text[k] === ']') cls = false; else if (text[k] === '/' && !cls) break; k++; }
   if (text[k] === '/') { k++; while (/[a-z]/.test(text[k] || '')) k++; out.push({t: 're', v: text.slice(i, k)}); i = k; continue; }
  }
  const p = PUNCT.find(x => text.startsWith(x, i)) || c;
  out.push({t: 'p', v: p}); i += p.length;
 }
 return out;
}
function groupsOf(tokens) { // nest (...), [...], {...} into {t:'g', open, items}
 const root = {items: []}, stack = [root];
 for (const tok of tokens) {
  if (tok.t === 'p' && '([{'.includes(tok.v)) { const g = {t: 'g', open: tok.v, items: []}; stack.at(-1).items.push(g); stack.push(g); }
  else if (tok.t === 'p' && ')]}'.includes(tok.v) && stack.length > 1) stack.pop();
  else stack.at(-1).items.push(tok);
 }
 return root.items;
}
const CLOSE = {'(': ')', '[': ']', '{': '}'};
function renderString(parts) {
 return '`' + parts.map(p => typeof p === 'string' ? p.replace(/[`\\]/g, '\\$&').replace(/\$\{/g, '\\${') : '${' + p.text + '}').join('') + '`';
}
function renderItems(items, brace, whole = false) { // a comma list; whole: these are the call's own arguments
 const segments = [[]];
 for (const it of items) { if (it.t === 'p' && it.v === ',') segments.push([]); else segments.at(-1).push(it); }
 return segments.map(seg => renderSegment(seg, brace, whole)).join(',');
}
function renderSegment(seg, brace, whole = false) {
 if (brace && seg.length === 1 && seg[0].t === 'id') return seg[0].v; // shorthand key {ref}
 // an argument that is only a name (`tail`, `body`, `...rest`) keeps it: with nothing else in the argument, the name is
 // all that says which value goes where (savedPost(tail,body,ref) and savedPost(body,tail,ref) are different calls)
 if (whole && seg.length === 1 && seg[0].t === 'id') return seg[0].v;
 if (whole && seg.length === 2 && seg[0].t === 'p' && seg[0].v === '...' && seg[1].t === 'id') return '...' + seg[1].v;
 const pieces = [[]], ops = [];
 for (const it of seg) { if ((it.t === 'p' || it.t === 'id') && LOW.has(it.v)) { ops.push(it.v); pieces.push([]); } else pieces.at(-1).push(it); }
 // a key whose value is just a name ({sha256:pin,project_ref:ref}) keeps the name: it is the whole value of that field
 if (brace && pieces.length === 2 && ops[0] === ':' && pieces[1].length === 1 && pieces[1][0].t === 'id') return renderPiece(pieces[0], true) + ':' + pieces[1][0].v;
 let out = '';
 pieces.forEach((piece, n) => { out += renderPiece(piece, brace && n === 0 && ops[0] === ':') + (n < ops.length ? (/^\w/.test(ops[n]) ? ' ' + ops[n] + ' ' : ops[n]) : ''); });
 return out;
}
function renderPiece(piece, isKey) {
 const operands = [[]];
 let plain = true;
 for (const it of piece) {
  if (it.t === 'p' && it.v === '+') operands.push([]);
  else { if (it.t === 'p' && ['-', '*', '/', '%', '**'].includes(it.v)) plain = false; operands.at(-1).push(it); }
 }
 if (plain && operands.length > 1 && operands.every(o => o.length) && operands.some(o => o.length === 1 && o[0].t === 'str')) {
  const parts = [];
  for (const o of operands) {
   if (o.length === 1 && o[0].t === 'str') o[0].parts.forEach(p => parts.push(typeof p === 'string' ? p : {text: renderItems(groupsOf(p.tokens), false)}));
   else parts.push({text: renderTokens(o, false)});
  }
  const merged = [];
  for (const p of parts) { if (typeof p === 'string' && typeof merged.at(-1) === 'string') merged[merged.length - 1] += p; else merged.push(p); }
  return renderString(merged);
 }
 return renderTokens(piece, isKey);
}
function renderTokens(items, isKey) {
 let out = '';
 items.forEach((it, k) => {
  const prev = items[k - 1], next = items[k + 1];
  let s;
  // the arguments of a call inside the argument (projectPath(ref,tail)) are rendered like the call's own: a whole-name
  // argument keeps its name
  if (it.t === 'g') s = it.open + renderItems(it.items, it.open === '{', it.open === '(' && !!prev && prev.t === 'id' && !KEYWORD_CALL.has(prev.v)) + CLOSE[it.open];
  else if (it.t === 'str') s = renderString(it.parts.map(p => typeof p === 'string' ? p : {text: renderItems(groupsOf(p.tokens), false)}));
  else if (it.t === 'id') {
   const property = prev && prev.t === 'p' && (prev.v === '.' || prev.v === '?.');
   const called = next && next.t === 'g' && next.open === '(';
   s = property || called || KEEP.has(it.v) || CONTEXT.has(it.v) || (isKey && items.length === 1) ? it.v : '·';
  } else s = it.v;
  if (/^[\w$]/.test(s) && /[\w$]$/.test(out)) out += ' ';
  out += s;
 });
 return out;
}
function requestShape(text) {
 return renderItems(groupsOf(tokensOf(text)), false, true);
}

module.exports = {strip, pair, functionsOf, blocksOf, undefinedTriggers, callsOf, requestShape, tokensOf};
