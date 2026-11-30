// Request snapshot against main (990116b6): every call of a request function in the Wiki V1 sources must send the same
// request as before. The fixture request-calls-990116b6.json holds, per file, the calls of liveRequest, livePost, ncRequest,
// wikiChatPost, fetch and the wrappers around them as they were on 990116b6 (callee and the text of each argument).
// The current files are scanned the same way and compared call by call, in order. The only allowed difference is one
// extra last argument that hands over the control (`trigger`, `control`, `b`, `...rest`), and only on a call that already
// carries a body (two or more arguments): a read (one argument) has no body and no control. A different path, a body
// built another way, an argument moved or a read that became a write are all failures.
// This compares call sites (what each call asks for), not a run of the pages; test_wiki_v1_write_flow.cjs runs the real
// wrapper chain and the click handlers. To rebuild the fixture from main: V1_SNAPSHOT_BUILD=1 node test_wiki_v1_request_snapshot.cjs
// (needs git and the 990116b6 commit). To check another checkout: V1_SNAPSHOT_ROOT=<harness-ui folder of that checkout>.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const {execFileSync} = require('node:child_process');
const {callsOf} = require('./v1_scan_util.cjs');

const CALLEES = ['liveRequest', 'canonicalOldRequest', 'wsPrevRequest', 'ncRequest', 'wikiChatPost', 'livePost', 'savedPost', 'canonicalOldPost', 'realOldRequest', 'fetch'];
const EXTRA = new Set(['trigger', 'control', 'b', '...rest']);
const FIXTURE = path.join(__dirname, 'request-calls-990116b6.json');
const ROOT = process.env.V1_SNAPSHOT_ROOT || __dirname;
const listFiles = root => [
 ...fs.readdirSync(root).filter(n => /^(wiki-.*|v9-.*|stage2_display)\.js$/.test(n)),
 ...(fs.existsSync(path.join(root, 'renderer/src')) ? fs.readdirSync(path.join(root, 'renderer/src')).filter(n => n.endsWith('.js')).map(n => 'renderer/src/' + n) : [])
];
const snapshot = read => {
 const out = {};
 for (const [file, src] of read()) { const calls = callsOf(src, CALLEES).map(c => ({callee: c.callee, args: c.args})); if (calls.length) out[file] = calls; }
 return out;
};

if (process.env.V1_SNAPSHOT_BUILD) {
 const files = execFileSync('git', ['ls-tree', '-r', '--name-only', '990116b6', 'harness-ui'], {cwd: path.join(__dirname, '..'), encoding: 'utf8'}).split('\n')
  .filter(n => /^harness-ui\/((wiki-[^/]*|v9-[^/]*|stage2_display)\.js|renderer\/src\/[^/]*\.js)$/.test(n));
 const read = function* () { for (const n of files) yield [n.slice('harness-ui/'.length), execFileSync('git', ['show', '990116b6:' + n], {cwd: path.join(__dirname, '..'), encoding: 'utf8', maxBuffer: 1 << 28})]; };
 fs.writeFileSync(FIXTURE, JSON.stringify(snapshot(read), null, 1) + '\n', 'utf8');
 console.log('fixture written:', files.length, 'files');
 process.exit(0);
}

// Reads added on purpose after 990116b6 (file -> argument text). They are GETs: the page re-reads the overview when the
// service answers 409 stage1-library-ledger-state-stale (real-runtime.js realRestate), see test_wiki_v1_stale_state.cjs.
// Keyed by file and callee, so no other callee in the file gets the same allowance.
// refresh-after-write branch: the candidate pages the researcher had opened are read again (GET screening page), and the paper record read moved
// from the click handler into realFetchPaperRecord so a refresh can read the selected paper again (same path, the index is a parameter now).
const MOVED_READS = {'renderer/src/real-runtime.js|liveRequest': {
 'projectPath(ref,`stage1/screening-detail/${p.input_version}/${s.ledger.state_sha256}/${l.projection_sha256}/${paperButton.dataset.realPaper}`)': 'projectPath(ref,`stage1/screening-detail/${p.input_version}/${s.ledger.state_sha256}/${l.projection_sha256}/${index}`)'}};
// gap 33 follow-up: the next page of the model history (GET models/actions/{offset}, project_host.py HISTORY_ROUTE), read on the
// researcher's click 「读取更多 Codex 任务」 so a paper's reading draft past the first 32 jobs can be found (real-runtime.js realHistoryMore).
const ADDED_READS = {'renderer/src/real-runtime.js|liveRequest': ["projectPath(ref,'overview')", 'projectPath(ref,`stage1/screening/${p.input_version}/${s.ledger.state_sha256}/${value.next_offset}/${value.projection_sha256}`)', "projectPath(ref,'models/actions/'+offset)"]};
// Callees that did not exist on 990116b6, with the calls each file may make to them (the wrapper that counts POSTs in real-runtime.js).
// realBatchRead: the batch-reading status read from a hold record (GET progression with headers only, no body; review-601 P1-1).
const ADDED_CALLEES = {'renderer/src/real-runtime.js|realOldRequest': ['path,body,...rest', 'path,body,...rest'],
 'renderer/src/real-runtime.js|fetch': ["projectPath(ref,'progression'),{headers:{Authorization:'Bearer '+credential},cache:'no-store',credentials:'same-origin'}"]};

// The differences between a baseline call list and the current one, as readable strings.
// Writes (calls with a body: two or more arguments) are compared call by call, in order, as before. Reads (one argument)
// are compared as a set per file: every read of the baseline must still be there with the same text, and a read that is
// not in the baseline must be listed in ADDED_READS. A read cannot write, so moving it inside the file is not a change of
// what the page asks for; a read that gained an argument is no longer a read and is reported as missing.
function compare(baseline, current) {
 const problems = [];
 for (const [file, old] of Object.entries(baseline)) {
  if (!Object.hasOwn(current, file)) continue; // a file that no longer exists has no calls to compare
  const now = current[file];
  for (const callee of new Set(old.map(c => c.callee))) {
   const before = old.filter(c => c.callee === callee), after = now.filter(c => c.callee === callee);
   const readsBefore = before.filter(c => c.args.length === 1).map(c => c.args[0]), readsAfter = after.filter(c => c.args.length === 1).map(c => c.args[0]);
   const left = [...readsAfter];
   for (const text of readsBefore) { const moved = (MOVED_READS[file + '|' + callee] || {})[text], to = moved === undefined ? -1 : left.indexOf(moved); if (to >= 0) { left.splice(to, 1); continue; } const at = left.indexOf(text); if (at < 0) problems.push(`${file}: ${callee} read is gone: ${callee}(${text})`); else left.splice(at, 1); }
   const allowed = [...(ADDED_READS[file + '|' + callee] || [])];
   for (const text of left) { const at = allowed.indexOf(text); if (at < 0) problems.push(`${file}: ${callee} read added without being listed: ${callee}(${text})`); else allowed.splice(at, 1); }
   const writesBefore = before.filter(c => c.args.length >= 2), writesAfter = after.filter(c => c.args.length >= 2);
   // Calls are matched by order within the file and callee; added calls at the end are new code and not compared.
   for (let i = 0; i < writesBefore.length; i++) {
    const a = writesBefore[i].args, b = writesAfter[i]?.args;
    if (!b) { problems.push(`${file}: ${callee} call #${i + 1} (${a[0]}) is gone`); continue; }
    if (JSON.stringify(a) === JSON.stringify(b)) continue;
    const handsOver = b.length === a.length + 1 && a.length >= 2 && EXTRA.has(b[b.length - 1]) && JSON.stringify(a) === JSON.stringify(b.slice(0, -1));
    if (!handsOver) problems.push(`${file}: ${callee} call #${i + 1} changed\n   was: ${callee}(${a.join(', ')})\n   now: ${callee}(${b.join(', ')})`);
   }
  }
 }
 // a callee that the baseline does not have in this file: only the listed wrapper calls, with exactly the listed arguments
 for (const [file, calls] of Object.entries(current)) {
  const known = new Set((baseline[file] || []).map(c => c.callee));
  for (const callee of new Set(calls.map(c => c.callee))) {
   if (known.has(callee)) continue;
   const wanted = [...(ADDED_CALLEES[file + '|' + callee] || [])];
   for (const call of calls.filter(c => c.callee === callee)) {
    const at = wanted.indexOf(call.args.join(','));
    if (at < 0) problems.push(`${file}: new callee ${callee} called with (${call.args.join(', ')}) and not listed`); else wanted.splice(at, 1);
   }
  }
 }
 return problems;
}

const baseline = () => JSON.parse(fs.readFileSync(FIXTURE, 'utf8'));
const current = () => snapshot(function* () { for (const n of listFiles(ROOT)) yield [n, fs.readFileSync(path.join(ROOT, n), 'utf8')]; });

test('every request call keeps the request it sent on main 990116b6 (only the control argument may be added)', () => {
 const base = baseline(), now = current();
 const entries = Object.values(base).reduce((sum, calls) => sum + calls.length, 0);
 assert.ok(entries >= 80, 'the baseline holds the real calls (' + entries + ')');
 assert.deepEqual(compare(base, now), [], 'request calls that changed against 990116b6:');
});

test('the comparison catches the regression of da9e9ef6 (a read given the control as an extra argument) and other changes', () => {
 const base = baseline(), now = current();
 const file = 'v9-materials.js';
 const mutate = (from, to) => { const copy = JSON.parse(JSON.stringify(now)); const call = copy[file].find(c => c.args[0].includes(from)); assert.ok(call, from); to(call); return compare(base, copy); };
 assert.deepEqual(compare(base, now), []);
 const read = mutate("'/api/v9/workflows/'", call => { call.args.push('b'); });
 assert.ok(read.length >= 1, 'the GET with an extra argument is found (it also shifts the writes after it, so more than one line is fine)');
 assert.ok(read.some(line => /workflows/.test(line)) && read.some(line => /read is gone/.test(line)), 'the read is reported as gone');
 assert.equal(mutate("'/api/v9/draft'", call => { call.args[1] = '{id:m.id}'; }).length, 1, 'a changed body is found');
 assert.equal(mutate("'/api/v9/register'", call => { call.args[0] = "'/api/v9/other'"; }).length, 1, 'a changed path is found');
 assert.equal(mutate("'/api/v9/register'", call => { call.args[call.args.length - 1] = 'ref'; }).length, 1, 'an extra argument that is not the control is found');
 assert.ok(now[file].some(c => c.args[0].includes("'/api/v9/register'") && c.args.at(-1) === 'b'), 'register hands the control over, and that is allowed');
});

test('a new request wrapper that is not listed is reported, and an added read is only allowed for its own callee', () => {
 const base = baseline(), now = current();
 const copy = JSON.parse(JSON.stringify(now));
 copy['renderer/src/real-runtime.js'].push({callee: 'realOldRequest', args: ['somewhere', 'body']});
 assert.ok(compare(base, copy).some(line => /new callee realOldRequest/.test(line)), 'an unlisted call to the wrapper is found');
 const other = JSON.parse(JSON.stringify(now));
 other['renderer/src/real-runtime.js'].push({callee: 'livePost', args: ["projectPath(ref,'overview')"]});
 assert.ok(compare(base, other).some(line => /livePost read added without being listed/.test(line)), 'the overview allowance belongs to liveRequest only');
});
