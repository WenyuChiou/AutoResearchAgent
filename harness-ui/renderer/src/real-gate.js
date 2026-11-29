// ---- The one gate in front of the backend's intake lock (first module of /app.js, build_v7.py, so nothing is sent before it).
// While a source fetch, its follow-up parse or a Codex reading is in flight (a "hold", kept in realHolds), the page sends no request
// that takes ProjectIntakeService._lock: that lock belongs to the whole Host process, a project GET holds it for 10-45 s, and a source
// job's guard waits only 2 s for it (portable_source_worker_profile.py:108; see REAL_LONG_POLICY in real-runtime.js).
// Which requests take the lock (backend read for this gate):
//   GET  /api/projects...            every project read (project_host.py:840-937; source routes project_stage1_source_http.py:36-44;
//                                    progression wiki_project_progression_http.py:22; run grant wiki_stage1_run_grant_http.py:148)
//   GET  /api/v9/chat/state          harness_chat.py:372 status -> harness_chat_tools.py:110 projects.read
//   GET  /api/v9/materials, /files/  materials_http.py:16-21 material_project -> projects.read (project_intake.py:736)
//   POST /api/projects...            every project write goes through ProjectIntakeService._perform under the lock (project_intake.py:159)
//                                    or takes it itself (run grant :283/:441, progression, stage2 continuation wiki_stage2_continuation.py:209)
//   POST /api/v9/chat/send           harness_chat.py:581 start -> tools.context -> projects.read; answer resumes a turn whose tools read the
//                                    project (harness_chat_tools.py:232); reconcile is held too (not a stop)
//   POST /api/v9/register, import-packet, upload/start|chunk|finish   materials_http.py:79-84 material_project
// Stop and cancel stay reachable (they are safety controls; the page asks first, realStopGate in real-runtime.js):
//   models/native/interrupt, models/retire, /api/v9/chat/stop (harness_chat.py:773, no project read), /api/v9/upload/abort (a quick read).
// Not held: /v7-case.json and the saved views (static), /api/v7/... (native_routes.py, own sqlite), /api/v9/packets|workflows|workflow/prepare|
// draft (materials_http.py: store calls only).
const REAL_LOCKED_READ=/^\/api\/projects(?:[\/?]|$)|^\/api\/v9\/chat\/state(?:[?]|$)|^\/api\/v9\/materials(?:[?]|$)|^\/api\/v9\/files\//;
const REAL_LOCKED_WRITE=/^\/api\/projects(?:[\/?]|$)|^\/api\/v9\/chat\/|^\/api\/v9\/(?:register|import-packet|upload\/(?:start|chunk|finish))(?:[?]|$)/;
const REAL_STOP_ROUTE=/^\/api\/projects\/[^\/?]+\/models\/(?:native\/interrupt|retire)(?:[?]|$)|^\/api\/v9\/chat\/stop(?:[?]|$)|^\/api\/v9\/upload\/abort(?:[?]|$)/;
// What the gate does with a request: 'read' (held, may ask), 'write' (held, never asks), null (goes out).
function realGateKind(url,method){
 const u=String(url),m=String(method||'GET').toUpperCase();
 if(m==='GET')return REAL_LOCKED_READ.test(u)?'read':null;
 if(REAL_STOP_ROUTE.test(u))return null;
 return REAL_LOCKED_WRITE.test(u)?'write':null;
}
// ---- The hold records. One list for the whole browser (localStorage, every tab of this Host), kept in step between tabs by the
// storage event. A record is {ref, kind, until (ms), estimated, origin, afterRead}; `until` is its expiry: a record past it holds
// nothing, and one more than REAL_HOLD_KEEP_MS past it is dropped when the list is read. Writers read the list first (realHoldsLoad),
// change it, and write it back (realHoldsSave), so one tab does not bring back a record another tab has settled.
const REAL_HOLD_STORE='v1-long-holds',REAL_HOLD_KEEP_MS=10*60*1000;
const realHolds=new Map();
function realHoldsLoad(){
 let rows=[];
 try{rows=JSON.parse(localStorage.getItem(REAL_HOLD_STORE)||'[]');}catch(_){rows=null;}
 if(!Array.isArray(rows))return; // storage unreadable: keep what this tab knows
 const now=Date.now();realHolds.clear();
 for(const row of rows)if(Array.isArray(row)&&typeof row[0]==='string'&&row[1]&&Number.isFinite(row[1].until)&&row[1].until>now-REAL_HOLD_KEEP_MS)realHolds.set(row[0],row[1]);
}
function realHoldsSave(){
 const now=Date.now();
 for(const [key,hold] of realHolds)if(!(hold.until>now-REAL_HOLD_KEEP_MS))realHolds.delete(key);
 try{if(realHolds.size)localStorage.setItem(REAL_HOLD_STORE,JSON.stringify([...realHolds]));else localStorage.removeItem(REAL_HOLD_STORE);}catch(_){}
}
realHoldsLoad();
if(typeof window==='object'&&window&&typeof window.addEventListener==='function')window.addEventListener('storage',e=>{
 if(e&&e.key!==REAL_HOLD_STORE&&e.key!==null)return;
 realHoldsLoad();
 if(typeof livePaint==='function')try{livePaint();}catch(_){}
});
const realHoldActive=(now=Date.now())=>[...realHolds.values()].some(hold=>hold.until>now);
// Reads the researcher let through: one refresh (realReadDepth), the confirm box (realConfirmUntil), the policy's own read at a hold's
// limit (realReadWindowUntil).
let realReadDepth=0,realReadWindowUntil=0,realConfirmUntil=0;
function realGateBlocked(now=Date.now()){return realReadDepth===0&&realHoldActive(now)&&now>=realReadWindowUntil&&now>=realConfirmUntil;}
// A read the researcher started (a click or a change just before it) may open the confirm box. A read the page started by itself
// (page load, timer, background record reads) only puts 「已暂停自动读取」 in the hold bar (rt.autoReadHeld): no dialog pops up.
const REAL_USER_INTENT_MS=3000;
let realUserIntentUntil=0;
function realUserIntent(now=Date.now()){return now<realUserIntentUntil;}
if(typeof document==='object'&&document&&typeof document.addEventListener==='function')for(const type of ['click','change'])document.addEventListener(type,e=>{
 const t=e&&e.target;
 if(t&&typeof t.closest==='function'&&t.closest('[data-ws-refresh-confirm],[data-ws-stop-confirm]'))return; // the answer to the box itself
 realUserIntentUntil=Date.now()+REAL_USER_INTENT_MS;
},true);
function realGateHeld(kind){
 if(kind!=='read')return;
 if(realUserIntent()){if(!rt.refreshConfirm){rt.refreshConfirm=true;livePaint();}}
 else if(!rt.autoReadHeld){rt.autoReadHeld=true;livePaint();}
}
const realNativeFetch=typeof fetch==='function'?fetch:null;
if(realNativeFetch)fetch=function(url,init){
 const kind=realGateKind(url,init&&init.method);
 if(kind&&realGateBlocked()){
  const error=new Error(kind==='read'?'read-held-by-long-job':'write-held-by-long-job');error.v1Held=true;
  queueMicrotask(()=>{try{realGateHeld(kind);}catch(_){}});
  return Promise.reject(error);
 }
 return realNativeFetch.apply(this,arguments);
};
