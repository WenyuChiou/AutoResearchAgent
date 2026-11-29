// English and Traditional Chinese screens of Wiki V1 must not show Simplified-Chinese leftovers: full-width punctuation or
// Chinese text written straight into a template (outside v1t), full-width punctuation or Chinese brackets in an English
// copy-table value, and Simplified-only characters in a Traditional value. Repeatable: node --test test_wiki_v1_en_punctuation.cjs
// ("Consent to external search：Not ticked" came from a template that wrote the full-width colon itself.)
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');
require('./v1_text_shim.cjs');
const {scanTemplates, FULLWIDTH} = require('./v1_punctuation_scan.cjs');

const read = name => fs.readFileSync(path.join(__dirname, name), 'utf8');
// the module list is the one the copy-table test keeps
const MODULES = read('test_wiki_v1_text.cjs').match(/const TRANSLATED = \[([^\]]*)\]/)[1].split(',').map(item => item.trim().replace(/'/g, ''));
// Deliberate: the language picker shows each language in its own script; v1Split looks for the Chinese full stop in a
// sentence the service wrote in Chinese (it is a search key, not shown text).
const ALLOWED = [
 ['wiki-v1-global.js', '简体中文</option>'], ['wiki-v1-global.js', '繁體中文</option>'],
 ['wiki-v1.js', '。']
];
// new vm.Script(...) is not patched by the shim, so the copy table is loaded exactly once into each of these contexts
const loadText = lang => {
 const context = vm.createContext({apps: [{lang}], console: {warn() {}}});
 new vm.Script(read('wiki-v1-text.js') + '\nthis.__t = {v1Text};').runInContext(context);
 return context;
};
const textTable = () => loadText('zh').__t.v1Text;

test('no template writes Chinese text or full-width punctuation outside v1t()', () => {
 const found = [];
 for (const name of MODULES) {
  for (const hit of scanTemplates(read(name))) {
   if (ALLOWED.some(([file, text]) => file === name && hit.text.includes(text))) continue;
   found.push(`${name}:${hit.line} ${JSON.stringify(hit.text.slice(0, 60))}`);
  }
 }
 assert.deepEqual(found, [], 'wrap the text in v1t(), or use v1Colon()/v1Stop() for a separator:\n' + found.join('\n'));
});

test('no English copy-table value holds full-width punctuation, Chinese brackets or Chinese text', () => {
 const table = textTable();
 const bad = Object.keys(table).filter(key => FULLWIDTH.test(table[key].en) || /[一-鿿]/.test(table[key].en));
 assert.deepEqual(bad.map(key => table[key].en), []);
});

// Characters that exist only in the Simplified form (the Traditional form is a different character).
const SIMPLIFIED = /[这个课题还没后页点档项设为过时间导览载够发称线续决问许额检运资护验证编选历状态观览图们说请务应该开关闭认错误执结构总统计显单边记录转换质备删创试实据献论领简语择确调节参数写读网络现滤签类别与击]/;
test('no Traditional copy-table value holds a Simplified-only character', () => {
 const table = textTable();
 const bad = Object.keys(table).filter(key => SIMPLIFIED.test(table[key].tw)).map(key => table[key].tw);
 assert.deepEqual(bad, []);
});

test('the separators follow the language (v1Colon, v1Stop)', () => {
 const context = loadText('zh');
 const at = lang => { context.apps[0].lang = lang; return new vm.Script('[v1Colon(), v1Stop()]').runInContext(context); };
 assert.deepEqual(Array.from(at('en')), [': ', '. ']);
 assert.deepEqual(Array.from(at('zh')), ['：', '。']);
 assert.deepEqual(Array.from(at('tw')), ['：', '。']);
});

// the rendered consent step (the screen the report came from), in each language
const esc = value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');
function renderConfirmStep(lang) {
 const rt = {ref: 'project-a', meta: {run_limits: {model_calls: 5, seconds: 600, search_calls: 5, source_reads: 5, rounds: 5}}, loading: false, busy: false, pending: null, controlHeld: false, error: '',
  overview: {project: {project_ref: 'project-a', input_version: 1, revision: 2, brief_sha256: 'b'.repeat(64), settings: {consent: {external_search: false, public_source_read: true}}}}};
 const ctx = vm.createContext({rt, esc, apps: [{wikiS1: {}, lang}], TextEncoder, JSON, Set, Math, Date, Number, canonicalReadonly: () => false, wikiHomeArchiveBound: () => false,
  liveScopeValues: () => ({}), projectPath: (ref, tail) => `/api/projects/${ref}/${tail}`, wikiS1Tabs: {}, wikiS1Results: () => '', livePaint() {}, window: {RESEARCH_PROJECTS: {credential: 'x'}}, console: {warn() {}}});
 const ops = read('wiki-stage1-ops.js'), grant = read('wiki-stage1-grant.js');
 vm.runInContext(ops.slice(0, ops.indexOf('// ---------- hooks into')), ctx);
 vm.runInContext(grant.slice(0, grant.indexOf('// ---------- hooks into')), ctx);
 vm.runInContext('wsgFormFor("project-a").confirming = "scope-1"; wsgFormFor("project-a").confirmingAt = 0;', ctx);
 return vm.runInContext('wsgConfirmStep()', ctx);
}
test('the consent step shows ": " in English and the full-width colon in Chinese', () => {
 const strip = html => html.replace(/<[^>]*>/g, '');
 const en = strip(renderConfirmStep('en'));
 assert.match(en, /Consent to external search: Not ticked/);
 assert.doesNotMatch(en, /[　-〿＀-￯一-鿿]/, en);
 assert.match(strip(renderConfirmStep('zh')), /同意外部检索：没勾：/);
 assert.match(strip(renderConfirmStep('tw')), /同意外部檢索：沒勾：/);
});
