// Test helper (not a test): the long-job shapes of the backend (fixtures/long_job_shapes.json), with their time fields set relative to
// the test clock. Every shape in the JSON names the backend file:line or the kind of real-run record it comes from; test_long_job_shapes.py checks the
// key sets and status values against the backend code. Tests take shapes from here instead of writing their own.
'use strict';
const SHAPES = require('./fixtures/long_job_shapes.json');

const clone = value => JSON.parse(JSON.stringify(value));
const iso = ms => new Date(ms).toISOString().replace('Z', '000+00:00'); // datetime.isoformat() with microseconds and +00:00
function walk(obj, path) {
 const parts = path.split('.');
 let at = obj;
 for (const part of parts.slice(0, -1)) { if (at[part] === undefined) throw new Error('fixture path missing: ' + path); at = at[part]; }
 return [at, parts.at(-1)];
}
function rebase(obj, times, nowMs) {
 for (const [path, format, offset] of times || []) {
  const [at, key] = walk(obj, path);
  if (!(key in at)) throw new Error('fixture time field missing: ' + path);
  at[key] = format === 'unix' ? nowMs / 1000 + offset : iso(nowMs + offset * 1000);
 }
 return obj;
}
const kind = name => { const k = SHAPES.kinds[name]; if (!k) throw new Error('no fixture kind ' + name); return k; };

// the 2xx body of the POST that dispatches a kind
function answer(name, nowMs, patch = {}) {
 const d = kind(name).dispatch;
 return Object.assign(rebase(clone(d.answer), d.times, nowMs), clone(patch));
}
// overview parts: `models` / `model_offers` replace the harness's; `stage1` keys are merged into its stage1
function apply(body, part) {
 for (const [key, value] of Object.entries(part)) {
  if (key === 'stage1') Object.assign(body.stage1, value); else body[key] = value;
 }
 return body;
}
function inflight(name, nowMs) { const s = kind(name).inflight; return rebase(clone(s.overview), s.times, nowMs); }

// ---- per kind, the overview part for a phase ----
// reading: 'running' (in flight), 'success', 'failure'; opts.operation / opts.status change the job row (both are backend values)
function reading(nowMs, phase = 'running', opts = {}) {
 const part = inflight('reading', nowMs);
 if (phase !== 'running') {
  const end = clone(kind('reading').terminal[phase].overview.models);
  Object.assign(part.models, end);
 }
 const job = part.models.jobs[0];
 if (opts.operation) { job.operation = opts.operation; part.model_offers.offers[0].operation = opts.operation; }
 if (opts.status) { job.status = opts.status; if (part.models.active_jobs.length) part.models.active_jobs[0].status = opts.status; }
 if (opts.withoutRow) part.models.jobs = []; // the job is older than the 32 rows models.jobs carries (project_model.py:1144)
 return part;
}
const SOURCE_KEY = Object.keys(SHAPES.kinds.source.inflight.overview.stage1.source_execution.jobs)[0];
// source: 'running', 'success' (observation saved, no follow-up yet), 'failure'; 'followup' / 'parsed' / 'followup-success' / 'followup-failure'
function source(nowMs, phase = 'running', opts = {}) {
 const part = inflight('source', nowMs);
 const se = part.stage1.source_execution, job = se.jobs[SOURCE_KEY];
 const fk = kind('sourceFollowup');
 if (phase === 'success' || phase === 'failure') Object.assign(job, clone(kind('source').terminal[phase].job_patch));
 if (['followup', 'parsed', 'followup-success', 'followup-failure'].includes(phase)) {
  const patch = rebase(clone(fk.inflight.job_patch), fk.inflight.times, nowMs);
  Object.assign(job, patch);
  if (phase === 'parsed') Object.assign(job.followup, clone(fk.inflight.parsed.followup_patch));
  if (phase === 'followup-success') Object.assign(job.followup, clone(fk.terminal.success.followup_patch));
  if (phase === 'followup-failure') Object.assign(job.followup, clone(fk.terminal.failure.followup_patch));
 }
 if (opts.grantExpiresIn !== undefined) se.grants['grant-1'].expires_at = nowMs / 1000 + opts.grantExpiresIn;
 if (opts.noGrant) se.grants = {};
 if (opts.noPipeline) delete se.source_saved_pipeline_registered;
 if (opts.followupDeadlineIn !== undefined && job.followup) job.followup.original_deadline_utc = iso(nowMs + opts.followupDeadlineIn * 1000);
 return part;
}
// bootstrap: 'dispatch-unobserved' (just dispatched), 'dispatching' (worker runs), 'success', 'failure'
function bootstrap(nowMs, phase = 'dispatching') {
 const part = inflight('bootstrap', nowMs), q = part.stage1.query_execution, k = kind('bootstrap');
 if (phase === 'dispatch-unobserved') { q.status = k.inflight.just_dispatched.job_status; q.jobs[0].status = q.status; }
 if (phase === 'success' || phase === 'failure') { q.status = k.terminal[phase].status; Object.assign(q.jobs[0], clone(k.terminal[phase].job_patch)); }
 return part;
}
// query: 'dispatch-unobserved', 'dispatching', 'success', 'failure', 'refused'
function query(nowMs, phase = 'dispatching') {
 const part = inflight('query', nowMs), s = part.stage1, row = s.query_execution.query_history.history[0], k = kind('query');
 if (phase === 'dispatch-unobserved') { row.status = k.inflight.just_dispatched.row_status; s.stage1_status = k.inflight.just_dispatched.stage1_status; }
 if (phase === 'success') { Object.assign(row, clone(k.terminal.success.row_patch)); delete s.stage1_status; delete s.ledger; }
 if (phase === 'failure') { Object.assign(row, clone(k.terminal.failure.row_patch)); s.stage1_status = k.terminal.failure.stage1_status; }
 if (phase === 'refused') { Object.assign(row, clone(k.terminal.failure.refused_row_patch)); delete s.stage1_status; delete s.ledger; }
 return part;
}

module.exports = {SHAPES, clone, iso, answer, apply, reading, source, bootstrap, query, SOURCE_KEY};
