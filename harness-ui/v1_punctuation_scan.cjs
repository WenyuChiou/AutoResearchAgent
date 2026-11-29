// Test helper (not a test): finds Chinese text and full-width punctuation that is written straight into an HTML template
// literal of a Wiki V1 module, outside any v1t('...') call. Such text cannot be translated, so it shows up in English (and
// in Traditional Chinese with the Simplified form). Strings in '...' and "..." are skipped on purpose: they are v1t keys or
// copy-table values that v1t() translates at the point of use. Comments are skipped too.
'use strict';

const FULLWIDTH = /[　-〿＀-￯]/;
const HAN = /[一-鿿]/;

function scanTemplates(source) {
 const hits = [];
 const braces = [];
 let mode = 'code', brace = 0, i = 0, line = 1, seg = '', segLine = 1;
 const n = source.length;
 const flush = () => {
  if (seg && (FULLWIDTH.test(seg) || HAN.test(seg))) hits.push({line: segLine, text: seg});
  seg = '';
 };
 while (i < n) {
  const c = source[i], d = source[i + 1];
  if (mode === 'code') {
   if (c === '\n') line++;
   if (c === '/' && d === '/') { while (i < n && source[i] !== '\n') i++; continue; }
   if (c === '/' && d === '*') { i += 2; while (i < n && !(source[i] === '*' && source[i + 1] === '/')) { if (source[i] === '\n') line++; i++; } i += 2; continue; }
   if (c === "'" || c === '"') {
    const start = i;
    i++;
    while (i < n && source[i] !== c && source[i] !== '\n') { if (source[i] === '\\') i++; i++; }
    // A quoted string made only of full-width punctuation (a separator such as '，' or '；') is joined into visible text
    // without a translation; a string that is the argument of v1t() is translated where it is used.
    const body = source.slice(start + 1, i);
    if (body && FULLWIDTH.test(body) && !HAN.test(body) && !/v1t\(\s*$/.test(source.slice(Math.max(0, start - 8), start))) hits.push({line, text: body});
    i++; continue;
   }
   if (c === '`') { mode = 'template'; seg = ''; segLine = line; i++; continue; }
   if (c === '{') brace++;
   if (c === '}') {
    if (braces.length && brace === braces[braces.length - 1]) { braces.pop(); mode = 'template'; seg = ''; segLine = line; i++; continue; }
    brace--;
   }
   i++; continue;
  }
  if (c === '\\') { seg += c + (d || ''); i += 2; continue; }
  if (c === '`') { flush(); mode = 'code'; i++; continue; }
  if (c === '$' && d === '{') { flush(); braces.push(brace); mode = 'code'; i += 2; continue; }
  if (c === '\n') line++;
  seg += c; i++;
 }
 return hits;
}

module.exports = {scanTemplates, FULLWIDTH, HAN};
