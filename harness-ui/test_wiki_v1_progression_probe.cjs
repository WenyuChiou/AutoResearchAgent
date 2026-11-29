// "GET /api/projects/<id>/progression -> 404" in the console of a project sitting at Stage 1. The route exists only on a Host
// started with run_v9_progression.py (a consent file); on any other Host the page asked for it anyway, once per revision, and
// the browser logged every 404. The Host now says so in /v7-case.json (stage_progression_registered); the page asks only
// when the Host says the route is there.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');
require('./v1_text_shim.cjs');

const ops = fs.readFileSync(path.join(__dirname, 'wiki-stage1-ops.js'), 'utf8');
const slice = (from, to) => { const a = ops.indexOf(from), b = ops.indexOf(to, a); assert.ok(a >= 0 && b > a, from); return ops.slice(a, b); };

function load(meta, responder) {
 const calls = [];
 const rt = {ref: 'p', meta, overview: {project: {input_version: 1, revision: 1}}};
 const context = vm.createContext({rt, apps: [{lang: 'zh'}], window: {RESEARCH_PROJECTS: {credential: 'c'}}, console,
  projectPath: (ref, tail = '') => `/api/projects/${ref}${tail ? '/' + tail : ''}`, livePaint() {},
  wsAllowedProgress: new Set(['not-started', 'saved', 'waiting-for-project-scope', 'waiting-for-predecessor', 'in-progress']),
  fetch: async url => { calls.push(url); const out = responder(url); return {ok: out.status < 400, status: out.status, json: async () => out.body}; }});
 vm.runInContext(slice('function wsProgKey()', '// The only write on this page that bypasses livePost'), context);
 return {context, calls, rt};
}

test('a Host that does not register the progression route is not asked for it', async () => {
 const h = load({kind: 'V7RuntimeConfiguration', stage_progression_registered: false}, () => ({status: 404, body: {error: 'not-found'}}));
 await vm.runInContext('wsProgLoad()', h.context);
 assert.deepEqual(h.calls, []);
 assert.equal(h.rt.wsProg.state, 'absent');
 // a new revision of the project does not ask either
 h.rt.overview.project.revision = 2;
 await vm.runInContext('wsProgLoad()', h.context);
 assert.deepEqual(h.calls, []);
});

test('a Host that registers it is asked once per revision, as before', async () => {
 const h = load({kind: 'V7RuntimeConfiguration', stage_progression_registered: true}, () => ({status: 200, body: {status: 'not-started'}}));
 await vm.runInContext('wsProgLoad()', h.context);
 assert.deepEqual(h.calls, ['/api/projects/p/progression']);
 assert.equal(h.rt.wsProg.state, 'read');
});

test('a Host that does not say (an older Host) is still probed, and a 404 is "absent"', async () => {
 const h = load({kind: 'V7RuntimeConfiguration'}, () => ({status: 404, body: {error: 'not-found'}}));
 await vm.runInContext('wsProgLoad()', h.context);
 assert.equal(h.calls.length, 1);
 assert.equal(h.rt.wsProg.state, 'absent');
});
