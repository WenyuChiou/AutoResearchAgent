// Test helper (not a test): the batch-reading status shapes (fixtures/batch_reading_status_shapes.json) as the page receives them.
// shape(name, nowMs) merges a shape with its base and rewrites its `times` relative to the test clock.
'use strict';
const fs = require('node:fs');
const path = require('node:path');

const FIXTURE = JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures/batch_reading_status_shapes.json'), 'utf8'));
const clone = value => JSON.parse(JSON.stringify(value));
function merge(base, extra) {
 const out = clone(base);
 for (const [key, value] of Object.entries(extra)) out[key] = value && typeof value === 'object' && !Array.isArray(value) && out[key] && typeof out[key] === 'object' ? merge(out[key], value) : clone(value);
 return out;
}
function entry(name) { return FIXTURE.shapes[name]; }
function times(name) { const e = entry(name); return e.times || (e.base ? times(e.base) : []); }
function shape(name, nowMs = Date.now()) {
 const e = entry(name);
 const out = e.answer ? clone(e.answer) : merge(shape(e.base, nowMs), e.merge);
 if (e.answer || !e.base) {
  for (const [dotted, format, seconds] of times(name)) {
   const keys = dotted.split('.'), last = keys.pop();
   let node = out;
   for (const key of keys) node = node?.[key];
   if (!node || !(last in node)) continue;
   const at = nowMs + seconds * 1000;
   node[last] = format === 'unix' ? at / 1000 : new Date(at).toISOString().replace('Z', '+00:00');
  }
 }
 return out;
}
module.exports = {FIXTURE, shape};
