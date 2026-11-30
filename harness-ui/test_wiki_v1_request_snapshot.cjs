// Request snapshot against main (990116b6): every call of a request function in the Wiki V1 sources must send the same
// request as before. The fixture request-calls-990116b6.json holds, per file, the calls of liveRequest, livePost, ncRequest,
// wikiChatPost, fetch and the wrappers around them as they were on 990116b6 (callee and the original text of each argument);
// it is the raw scan of that commit and is not edited by hand.
// The current files are scanned the same way and compared per file and callee as multisets of request shapes (see compare()
// and requestShape in v1_scan_util.cjs): a temporary local renamed (a property chain's root, a name inside a concatenation),
// a template string written as a concatenation, spacing, comments, or a call moved inside the file do not fail; a different
// path, body field or field value name, another project ref, a read that became a write, a call gone, a page file gone
// (REMOVED_FILES), and a read, write or wrapper call that is new without being listed (ADDED_READS, ADDED_WRITES,
// ADDED_CALLEES; moved reads in MOVED_READS) do. Every listed call must exist in its file, so the lists stay exact.
// The only allowed extra is one last argument that hands over the control (`trigger`, `control`,
// `b`, `...rest`), and only on a call that already carries a body (two or more arguments): a read has no body and no control.
// A body built inside a helper (realLedgerBody(), liveBound()) is only seen as that call: its fields are covered by
// test_wiki_v1_write_flow.cjs, not here.
// This compares call sites (what each call asks for), not a run of the pages; test_wiki_v1_write_flow.cjs runs the real
// wrapper chain and the click handlers. To rebuild the fixture from main: V1_SNAPSHOT_BUILD=1 node test_wiki_v1_request_snapshot.cjs
// (needs git and the 990116b6 commit). To check another checkout: V1_SNAPSHOT_ROOT=<harness-ui folder of that checkout>.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const {execFileSync} = require('node:child_process');
const {callsOf, requestShape} = require('./v1_scan_util.cjs');

const CALLEES = ['liveRequest', 'canonicalOldRequest', 'wsPrevRequest', 'ncRequest', 'wikiChatPost', 'livePost', 'savedPost', 'canonicalOldPost', 'realOldRequest', 'fetch'];
const EXTRA = new Set(['trigger', 'control', 'b', '...rest']);
const FIXTURE = path.join(__dirname, 'request-calls-990116b6.json');
const ROOT = process.env.V1_SNAPSHOT_ROOT || __dirname;
const listFiles = root => [
 ...fs.readdirSync(root).filter(n => /^(wiki-.*|v9-.*|stage2_display)\.js$/.test(n)),
 ...(fs.existsSync(path.join(root, 'renderer/src')) ? fs.readdirSync(path.join(root, 'renderer/src')).filter(n => n.endsWith('.js')).map(n => 'renderer/src/' + n) : [])
];
// keepEmpty: a scanned file without calls is kept (as []), so a file whose calls are all gone is compared, not skipped.
const snapshot = (read, keepEmpty = false) => {
 const out = {};
 for (const [file, src] of read()) { const calls = callsOf(src, CALLEES).map(c => ({callee: c.callee, args: c.args})); if (calls.length || keepEmpty) out[file] = calls; }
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

// Writes that are new after 990116b6 (calls with a body), keyed like ADDED_READS. Writes removed or changed on purpose go in
// REMOVED_WRITES (the old text); a changed write needs both.
// realPostAgain (98f83de2): the confirmed stop request is sent again through the same livePost the click used (tail and body
// are the click's own; it was at the end of the file, where the old order-based comparison did not look).
const ADDED_WRITES = {'renderer/src/real-runtime.js|livePost': ['tail,body,ref']};
const REMOVED_WRITES = {};
// Page files of 990116b6 that were deleted on purpose (with all their request calls). None so far.
const REMOVED_FILES = [];

// The differences between a baseline call list and the current one, as readable strings.
// Every argument is compared by its request shape (requestShape in v1_scan_util.cjs): literal text, property names, object
// keys and called functions count; spacing, comments, local variable names, quote style and template-versus-concatenation
// do not. Within a file and callee, calls are compared as multisets, so moving a call inside the file (or reordering the
// functions) changes nothing, and a call inserted anywhere is found without shifting the others.
//  * Reads (one argument): every read of the baseline must still be there (or be listed in MOVED_READS with its new form);
//    a read that is not in the baseline must be listed in ADDED_READS. A read that gained an argument is no longer a read:
//    it is reported as gone and as an unlisted write.
//  * Writes (two or more arguments): every write of the baseline must still be there, with the same shapes, or with one
//    extra last argument that hands over the control (`trigger`, `control`, `b`, `...rest`, compared by its text); a write
//    that is not in the baseline must be listed in ADDED_WRITES. A gone and an added write with the same path are reported
//    as one changed write.
//  * A callee the file did not call on 990116b6: only the calls listed in ADDED_CALLEES.
function compare(baseline, current) {
 const problems = [];
 const shape = call => call.args.map(requestShape);
 const same = (a, b) => a.length === b.length && a.every((x, i) => x === b[i]);
 const shown = (callee, call) => `${callee}(${call.args.join(', ')})`;
 const take = (list, test) => { const at = list.findIndex(test); return at < 0 ? null : list.splice(at, 1)[0]; };
 for (const [file, old] of Object.entries(baseline)) {
  if (!Object.hasOwn(current, file)) { // current() keeps every scanned file, with or without calls: this file is gone
   if (!REMOVED_FILES.includes(file)) problems.push(`${file}: the file is gone with its ${old.length} request calls of 990116b6 (if removed on purpose, list it in REMOVED_FILES)`);
   continue;
  }
  const now = current[file];
  for (const callee of new Set(old.map(c => c.callee))) {
   const key = file + '|' + callee;
   const before = old.filter(c => c.callee === callee).map(c => ({...c, shape: shape(c)}));
   const after = now.filter(c => c.callee === callee).map(c => ({...c, shape: shape(c)}));
   // reads
   const left = after.filter(c => c.args.length === 1);
   const moved = Object.entries(MOVED_READS[key] || {}).map(([from, to]) => [requestShape(from), requestShape(to)]);
   for (const read of before.filter(c => c.args.length === 1)) {
    const to = moved.find(([from]) => from === read.shape[0]);
    if (to && take(left, c => c.shape[0] === to[1])) continue;
    if (!take(left, c => c.shape[0] === read.shape[0])) problems.push(`${file}: ${callee} read is gone: ${shown(callee, read)} (if it moved or changed on purpose, add old -> new to MOVED_READS['${key}'])`);
   }
   const allowed = (ADDED_READS[key] || []).map(requestShape);
   for (const read of left) if (allowed.indexOf(read.shape[0]) >= 0) allowed.splice(allowed.indexOf(read.shape[0]), 1);
   else problems.push(`${file}: ${callee} read added without being listed in ADDED_READS['${key}']: ${shown(callee, read)}`);
   // writes
   const pool = after.filter(c => c.args.length >= 2);
   const removed = (REMOVED_WRITES[key] || []).map(text => requestShape(text));
   let gone = [];
   for (const write of before.filter(c => c.args.length >= 2)) if (!take(pool, c => same(c.shape, write.shape))) gone.push(write);
   gone = gone.filter(write => !take(pool, c => c.args.length === write.args.length + 1 && EXTRA.has(c.args.at(-1)) && same(c.shape.slice(0, -1), write.shape)));
   gone = gone.filter(write => { const at = removed.indexOf(write.shape.join(',')); if (at < 0) return true; removed.splice(at, 1); return false; });
   const listed = (ADDED_WRITES[key] || []).map(text => requestShape(text));
   const added = pool.filter(c => { const at = listed.indexOf(c.shape.join(',')); if (at < 0) return true; listed.splice(at, 1); return false; });
   for (const write of gone) {
    const now = take(added, c => c.shape[0] === write.shape[0]);
    if (now) problems.push(`${file}: ${callee} write changed (a deliberate change goes in REMOVED_WRITES and ADDED_WRITES['${key}'])\n   was: ${shown(callee, write)}\n   now: ${shown(callee, now)}`);
    else problems.push(`${file}: ${callee} write is gone: ${shown(callee, write)} (if removed on purpose, list it in REMOVED_WRITES['${key}'])`);
   }
   for (const write of added) problems.push(`${file}: ${callee} write added without being listed in ADDED_WRITES['${key}']: ${shown(callee, write)}`);
  }
 }
 // a callee that the baseline does not have in this file: only the listed wrapper calls, with the listed arguments
 for (const [file, calls] of Object.entries(current)) {
  const known = new Set((baseline[file] || []).map(c => c.callee));
  for (const callee of new Set(calls.map(c => c.callee))) {
   if (known.has(callee)) continue;
   const wanted = (ADDED_CALLEES[file + '|' + callee] || []).map(requestShape);
   for (const call of calls.filter(c => c.callee === callee)) {
    const at = wanted.indexOf(call.args.map(requestShape).join(','));
    if (at < 0) problems.push(`${file}: new callee ${callee} called with (${call.args.join(', ')}) and not listed in ADDED_CALLEES['${file}|${callee}']`); else wanted.splice(at, 1);
   }
  }
 }
 // every registered call must still exist in its file (a listed file deleted, or a listed request gone, is reported too)
 const registered = [['ADDED_READS', ADDED_READS, c => c.args.length === 1], ['ADDED_WRITES', ADDED_WRITES, c => c.args.length >= 2],
  ['ADDED_CALLEES', ADDED_CALLEES, () => true], ['MOVED_READS', Object.fromEntries(Object.entries(MOVED_READS).map(([k, v]) => [k, Object.values(v)])), c => c.args.length === 1]];
 for (const [list, table, kind] of registered) for (const [key, texts] of Object.entries(table)) {
  const [file, callee] = key.split('|');
  if (!Object.hasOwn(current, file)) { problems.push(`${file}: listed in ${list}['${key}'] but the file is gone`); continue; }
  const pool = current[file].filter(c => c.callee === callee && kind(c)).map(c => c.args.map(requestShape).join(','));
  for (const text of texts) {
   const at = pool.indexOf(requestShape(text));
   if (at < 0) problems.push(`${file}: listed in ${list}['${key}'] but no such call: ${callee}(${text})`); else pool.splice(at, 1);
  }
 }
 return problems;
}

const baseline = () => JSON.parse(fs.readFileSync(FIXTURE, 'utf8'));
const current = () => snapshot(function* () { for (const n of listFiles(ROOT)) yield [n, fs.readFileSync(path.join(ROOT, n), 'utf8')]; }, true);

test('every request call keeps the request it sent on main 990116b6 (only the control argument may be added)', () => {
 const base = baseline(), now = current();
 const entries = Object.values(base).reduce((sum, calls) => sum + calls.length, 0);
 assert.ok(entries >= 80, 'the baseline holds the real calls (' + entries + ')');
 const scanned = Object.values(now).reduce((sum, calls) => sum + calls.length, 0);
 assert.ok(Object.keys(now).length > 0 && scanned >= 80, `the scan found the page files (${Object.keys(now).length} files, ${scanned} calls under ${ROOT})`);
 assert.deepEqual(compare(base, now), [], 'request calls that changed against 990116b6:');
});

test('the comparison catches the regression of da9e9ef6 (a read given the control as an extra argument) and other changes', () => {
 const base = baseline(), now = current();
 const file = 'v9-materials.js';
 const mutate = (from, to) => { const copy = JSON.parse(JSON.stringify(now)); const call = copy[file].find(c => c.args[0].includes(from)); assert.ok(call, from); to(call); return compare(base, copy); };
 assert.deepEqual(compare(base, now), []);
 const read = mutate("'/api/v9/workflows/'", call => { call.args.push('b'); });
 assert.ok(read.some(line => /workflows/.test(line) && /read is gone/.test(line)), 'the read is reported as gone');
 assert.ok(read.some(line => /workflows/.test(line) && /write added without being listed in ADDED_WRITES/.test(line)), 'and as an unlisted write');
 assert.equal(read.length, 2, read.join('\n'));
 const body = mutate("'/api/v9/draft'", call => { call.args[1] = '{id:m.id}'; });
 assert.equal(body.length, 1, 'a changed body is found: ' + body.join('\n'));
 assert.match(body[0], /write changed/);
 const pathChanged = mutate("'/api/v9/register'", call => { call.args[0] = "'/api/v9/other'"; });
 assert.ok(pathChanged.some(line => /write is gone: .*\/api\/v9\/register/.test(line)) && pathChanged.some(line => /write added without being listed in ADDED_WRITES.*\/api\/v9\/other/.test(line)), 'a changed path is found: ' + pathChanged.join('\n'));
 assert.equal(pathChanged.length, 2);
 assert.equal(mutate("'/api/v9/register'", call => { call.args[call.args.length - 1] = 'ref'; }).length, 1, 'an extra argument that is not the control is found');
 assert.ok(now[file].some(c => c.args[0].includes("'/api/v9/register'") && c.args.at(-1) === 'b'), 'register hands the control over, and that is allowed');
});

test('a new request wrapper that is not listed is reported, and an added read is only allowed for its own callee', () => {
 const base = baseline(), now = current();
 const copy = JSON.parse(JSON.stringify(now));
 copy['renderer/src/real-runtime.js'].push({callee: 'realOldRequest', args: ['somewhere', 'body']});
 assert.ok(compare(base, copy).some(line => /new callee realOldRequest .*ADDED_CALLEES/.test(line)), 'an unlisted call to the wrapper is found');
 const other = JSON.parse(JSON.stringify(now));
 other['renderer/src/real-runtime.js'].push({callee: 'livePost', args: ["projectPath(ref,'overview')"]});
 assert.ok(compare(base, other).some(line => /livePost read added without being listed in ADDED_READS/.test(line)), 'the overview allowance belongs to liveRequest only');
});

test('a write or read inserted anywhere is found, and the calls after it are still matched (multiset, not order)', () => {
 const base = baseline(), now = current();
 const file = 'renderer/src/real-runtime.js';
 const middle = Math.floor(now[file].length / 2);
 const write = JSON.parse(JSON.stringify(now));
 write[file].splice(middle, 0, {callee: 'livePost', args: ["'stage1/new-write'", '{...liveBound(),confirmed:true}']});
 assert.deepEqual(compare(base, write), [`${file}: livePost write added without being listed in ADDED_WRITES['${file}|livePost']: livePost('stage1/new-write', {...liveBound(),confirmed:true})`]);
 const first = JSON.parse(JSON.stringify(now));
 first[file].unshift({callee: 'livePost', args: ["'stage1/new-write'", 'body']});
 assert.equal(compare(base, first).length, 1, 'a write at the start does not shift the others');
 const read = JSON.parse(JSON.stringify(now));
 read[file].splice(middle, 0, {callee: 'liveRequest', args: ["projectPath(ref,'secret-read')"]});
 assert.deepEqual(compare(base, read), [`${file}: liveRequest read added without being listed in ADDED_READS['${file}|liveRequest']: liveRequest(projectPath(ref,'secret-read'))`]);
 const reordered = JSON.parse(JSON.stringify(now));
 for (const f of Object.keys(reordered)) reordered[f].reverse();
 assert.deepEqual(compare(base, reordered), [], 'calls moved inside a file are the same requests');
 const gone = JSON.parse(JSON.stringify(now));
 const at = gone[file].findIndex(c => c.callee === 'livePost' && requestShape(c.args[0]) === requestShape("'stage1/checkpoint'"));
 gone[file].splice(at, 1);
 assert.deepEqual(compare(base, gone), [`${file}: livePost write is gone: livePost('stage1/checkpoint', realLedgerBody()) (if removed on purpose, list it in REMOVED_WRITES['${file}|livePost'])`]);
 // a file that is still there but lost every call is compared (all its calls are reported gone), not skipped
 const emptied = JSON.parse(JSON.stringify(now));
 emptied['renderer/src/control-intent.js'] = [];
 const lost = compare(base, emptied);
 assert.equal(lost.length, base['renderer/src/control-intent.js'].length, lost.join('\n'));
 assert.ok(lost.every(line => line.startsWith('renderer/src/control-intent.js: ') && / is gone: /.test(line)));
 // a deleted page file is reported (review-615 P2-2), and so is a deleted file that the lists name
 const deleted = JSON.parse(JSON.stringify(now));
 delete deleted['renderer/src/control-intent.js'];
 assert.deepEqual(compare(base, deleted), [`renderer/src/control-intent.js: the file is gone with its ${base['renderer/src/control-intent.js'].length} request calls of 990116b6 (if removed on purpose, list it in REMOVED_FILES)`]);
 const runtime = JSON.parse(JSON.stringify(now));
 delete runtime[file];
 const runtimeGone = compare(base, runtime);
 assert.ok(runtimeGone.some(line => /real-runtime\.js: the file is gone/.test(line)) && runtimeGone.some(line => /listed in ADDED_WRITES\['renderer\/src\/real-runtime\.js\|livePost'\] but the file is gone/.test(line)), runtimeGone.join('\n'));
 // a listed call that no longer exists is reported: the lists stay exact
 const unlisted = JSON.parse(JSON.stringify(now));
 const added = unlisted[file].findIndex(c => c.callee === 'livePost' && c.args.join(',') === 'tail,body,ref');
 unlisted[file].splice(added, 1);
 assert.deepEqual(compare(base, unlisted), [`${file}: listed in ADDED_WRITES['${file}|livePost'] but no such call: livePost(tail,body,ref)`]);
});

test('request shapes ignore local names, spacing and template-versus-concatenation, and keep paths, fields and called functions', () => {
 const same = (a, b) => assert.equal(requestShape(a), requestShape(b), a + '  vs  ' + b);
 const differ = (a, b) => assert.notEqual(requestShape(a), requestShape(b), a + '  vs  ' + b);
 same("'stage1/expansion-'+action", '`stage1/expansion-${kind}`');
 same("projectPath(ref,`stage1/screening/${p.input_version}/${value.next_offset}`)", "projectPath( ref, 'stage1/screening/' + q.input_version + '/' + v.next_offset )");
 same('{...liveBound(),offer_ref:row.offer.offer_ref,confirmed:true}', '{ ...liveBound(), offer_ref: r.offer.offer_ref, /* note */ confirmed: true }');
 same("'/api/x'", '"/api/x"');
 differ("'stage1/expansion-'+action", "'stage1/expanded-'+action");
 differ('`a/${p.input_version}`', '`a/${p.index_sha256}`');
 differ('{offer_ref:o.offer_ref}', '{offer_sha256:o.offer_ref}');
 differ('{ref}', '{project}');
 differ('{...liveBound(),x:1}', '{...realLedgerBody(),x:1}');
 differ("projectPath(ref,'overview')", "otherPath(ref,'overview')");
 // an argument that is only a name keeps it: swapped or replaced pass-through arguments are different calls
 differ('tail,body,ref', 'body,tail,ref');
 differ('path', 'body');
 differ('path,body,...rest', 'path,body,...args');
 differ('/re/g', '/ra/g');
 // which project and which value: context names (ref, tail, ...), a call's whole-name arguments and a field whose value is
 // just a name keep the name (review-615 P1-1); the root of a property chain is still a local placeholder
 differ("projectPath(ref,'x')", "projectPath(otherRef,'x')");
 differ('projectPath(ref,tail)', 'projectPath(tail,ref)');
 differ('{sha256:pin,project_ref:ref}', '{sha256:ref,project_ref:pin}');
 differ('{input_version: inputVersion, brief_sha256: brief}', '{input_version: brief, brief_sha256: inputVersion}');
 differ("'stage1/'+ref", "'stage1/'+other");
 same('{a:x.y}', '{a:z.y}');
 same("'stage1/expansion-'+action", "'stage1/expansion-'+act");
 // a line comment inside a multi-line argument does not hide the fields after it
 const scan = text => callsOf(text, ['livePost'])[0].args.map(requestShape);
 assert.deepEqual(scan("livePost('stage1/x', {\n confirmed: true, // the click\n offer_ref: row.offer_ref\n});"), ['`stage1/x`', '{confirmed:true,offer_ref:·.offer_ref}']);
 assert.notDeepEqual(scan("livePost('stage1/x', {\n confirmed: true, // the click\n offer_ref: row.offer_ref\n});"),
  scan("livePost('stage1/x', {\n confirmed: true, // the click\n offer_sha256: row.offer_ref, drop: 1\n});"));
 // in the real files: a local renamed in a write and a concatenation written as a template still match the baseline
 const base = baseline(), now = current();
 const copy = JSON.parse(JSON.stringify(now));
 const file = 'renderer/src/expansion-ui.js';
 const call = copy[file].find(c => requestShape(c.args[0]) === requestShape("'stage1/expansion-'+action"));
 assert.ok(call, 'the expansion write');
 call.args[0] = call.args[0].startsWith('`') ? "'stage1/expansion-'+act" : '`stage1/expansion-${act}`';
 call.args[1] = call.args[1].replace(/\brow\./g, 'r.').replace(/\baction\b/g, 'act');
 assert.deepEqual(compare(base, copy), []);
 // but the name that is a field's whole value (user_input:note) is part of the request: renaming it is reported
 const renamed = JSON.parse(JSON.stringify(copy));
 const again = renamed[file].find(c => requestShape(c.args[0]) === requestShape("'stage1/expansion-'+action"));
 again.args[1] = again.args[1].replace(/\bnote\b/g, 'words');
 assert.equal(compare(base, renamed).length, 1);
});
