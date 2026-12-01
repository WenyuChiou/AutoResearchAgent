// ---- The one gate in front of the backend's intake lock (first module of /app.js, build_v7.py, so nothing is sent before it).
// While a source fetch, its follow-up parse or a Codex reading is in flight (a "hold", kept in realHolds), the page sends no request
// that takes ProjectIntakeService._lock: that lock belongs to the whole Host process, a project GET holds it for 10-45 s, and a source
// job's guard waits only 2 s for it (portable_source_worker_profile.py:108; see REAL_LONG_POLICY in real-runtime.js).
// Which requests take the lock (backend read for this gate):
//   GET  /api/projects...            every project read (project_host.py:840-937; source routes project_stage1_source_http.py:36-44;
//                                    progression wiki_project_progression_http.py:22 (let through during a batch-only hold, see
//                                    realBatchStatusRead below); run grant wiki_stage1_run_grant_http.py:148)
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
// A write-in-flight record (kind 'write', realWriteHoldStart below) holds nothing past its expiry, so it is not kept after it.
const realHoldKeep=hold=>hold&&hold.kind==='write'?0:REAL_HOLD_KEEP_MS;
function realHoldsLoad(){
 let rows=[];
 try{rows=JSON.parse(localStorage.getItem(REAL_HOLD_STORE)||'[]');}catch(_){rows=null;}
 if(!Array.isArray(rows))return; // storage unreadable: keep what this tab knows
 const now=Date.now();realHolds.clear();
 for(const row of rows)if(Array.isArray(row)&&typeof row[0]==='string'&&row[1]&&Number.isFinite(row[1].until)&&row[1].until>now-realHoldKeep(row[1]))realHolds.set(row[0],row[1]);
}
function realHoldsSave(){
 const now=Date.now();
 for(const [key,hold] of realHolds)if(!(hold.until>now-realHoldKeep(hold)))realHolds.delete(key);
 try{if(realHolds.size)localStorage.setItem(REAL_HOLD_STORE,JSON.stringify([...realHolds]));else localStorage.removeItem(REAL_HOLD_STORE);}catch(_){}
}
realHoldsLoad();
if(typeof window==='object'&&window&&typeof window.addEventListener==='function')window.addEventListener('storage',e=>{
 if(e&&e.key!==REAL_HOLD_STORE&&e.key!==null)return;
 realHoldsLoad();
 if(typeof livePaint==='function')try{livePaint();}catch(_){}
});
// Long-job holds (source fetch, reading, batch...): what the hold bar, the greyed writes, livePost's refusal and the stop confirm are about.
// A write-in-flight record is not one of them (realWriteHoldActive below).
const realHoldActive=(now=Date.now())=>[...realHolds.values()].some(hold=>hold.kind!=='write'&&hold.until>now);
// ---- Write in flight. Every project write waits for the intake lock and some run 1-2 minutes under it (repeated full ledger validation:
// model authorize/run, claim, coverage, checkpoint, prepare-delivery, deliver). A poll sent meanwhile only queues behind it and then
// takes the lock for 10-45 s itself, so the page's own follow-up read comes later still. While one of this page's writes is out
// (real-runtime.js liveRequest, the POST branch) a record {ref, kind:'write', tail, tab, until, origin:'write'} sits in the same shared
// list: every tab of the Host sees it (their reads queue behind the same lock) and pauses its polls, nothing else.
//   held:     the timer's /overview refresh (real-runtime.js realRefreshPaused) and the polled reads REAL_WRITE_HELD_READ (progression
//             status, chat state) sent outside a let-through refresh and not asked for by the researcher
//   not held: writes (the write itself, stop and cancel, another tab's write: they queue as before), reads the researcher asked for,
//             one-off reads (a Stage page, a paper record, the Harness record, the Stage 2/3 connection reads of /overview in
//             v9-stage-connections.js and stage2_display.js: held they would fail with no automatic retry)
// The record is removed by its own key when the write returns (any outcome) and on pagehide; until is a safety expiry for a tab that
// is gone without either (REAL_WRITE_HOLD_S: the longest writes take about 2 minutes; a write still out after it is no worse off than
// before this record existed: the polls queue again).
const REAL_WRITE_HOLD_S=180;
const REAL_WRITE_HELD_READ=/^\/api\/projects\/[^\/?]+\/progression(?:[?]|$)|^\/api\/v9\/chat\/state(?:[?]|$)/;
// the tab's id names its records (pagehide removes only its own); a random UUID where the browser has one
const realWriteTab='tab-'+(typeof crypto==='object'&&crypto&&typeof crypto.randomUUID==='function'?crypto.randomUUID():Date.now().toString(36)+'-'+Math.random().toString(36).slice(2,12));
let realWriteSeq=0;
const realWriteHoldActive=(now=Date.now())=>[...realHolds.values()].some(hold=>hold.kind==='write'&&hold.until>now);
function realWriteHoldStart(ref,tail){
 const key='write:'+realWriteTab+':'+(++realWriteSeq);
 realHoldsLoad();
 realHolds.set(key,{ref:typeof ref==='string'?ref:null,kind:'write',tail:String(tail||''),tab:realWriteTab,until:Date.now()+REAL_WRITE_HOLD_S*1000,estimated:true,origin:'write',afterRead:false});
 realHoldsSave();
 return key;
}
// Only the record this write made goes: any other record (a batch or long-job hold, another tab's or another project's) is left as it is.
function realWriteHoldEnd(key){
 realHoldsLoad();
 if(realHolds.delete(key))realHoldsSave();
}
function realWriteHoldBlocks(url,now=Date.now()){
 return realUserRead===0&&realReadDepth===0&&now>=realConfirmUntil&&REAL_WRITE_HELD_READ.test(String(url))&&realWriteHoldActive(now);
}
if(typeof window==='object'&&window&&typeof window.addEventListener==='function')window.addEventListener('pagehide',()=>{
 realHoldsLoad();
 let mine=false;
 for(const [key,hold] of realHolds)if(hold.kind==='write'&&hold.tab===realWriteTab){realHolds.delete(key);mine=true;}
 if(mine)realHoldsSave();
});
// Reads the researcher let through: one refresh (realReadDepth), the confirm box (realConfirmUntil), the policy's own read at a hold's
// limit (realReadWindowUntil).
let realReadDepth=0,realReadWindowUntil=0,realConfirmUntil=0;
function realGateBlocked(now=Date.now()){return realReadDepth===0&&realHoldActive(now)&&now>=realReadWindowUntil&&now>=realConfirmUntil;}
// A read the researcher asked for says so explicitly: realAsUser(() => liveRequest(path)) for a single read (the flag is set while the
// call runs; liveRequest reaches fetch synchronously, so the gate sees it), liveRefresh(ref, {user: true}) for a refresh. Only such a read
// opens the confirm box when the gate holds it. Every other read (page load, timer,
// background record reads) only puts 「已暂停自动读取」 in the hold bar (rt.autoReadHeld): no dialog pops up.
let realUserRead=0;
function realAsUser(run){realUserRead++;try{return run();}finally{realUserRead--;}}
function realGateHeld(kind,user){
 if(kind!=='read')return;
 if(user===true){if(!rt.refreshConfirm){rt.refreshConfirm=true;livePaint();}}
 else if(!rt.autoReadHeld){rt.autoReadHeld=true;livePaint();}
}
// While the only holds are batch readings (REAL_LONG_POLICY.batch in real-runtime.js), the progression status read still goes out: it is
// how the page sees the background run end (the backend skips the ledger replay while a run is live, wiki_project_progression_http.py
// :479-483 on cc/stage1-run-grant-background-20261129). Any other hold in flight (a source fetch, a reading) holds it as before.
const REAL_BATCH_STATUS=/^\/api\/projects\/[^\/?]+\/progression(?:[?]|$)/;
function realBatchStatusRead(url,method,now=Date.now()){
 if(String(method||'GET').toUpperCase()!=='GET'||!REAL_BATCH_STATUS.test(String(url)))return false;
 const live=[...realHolds.values()].filter(hold=>hold.kind!=='write'&&hold.until>now); // a write in flight is judged by realWriteHoldBlocks
 return live.length>0&&live.every(hold=>hold.kind==='batch');
}
const realNativeFetch=typeof fetch==='function'?fetch:null;
if(realNativeFetch)fetch=function(url,init){
 const kind=realGateKind(url,init&&init.method);
 if(kind&&realGateBlocked()&&!realBatchStatusRead(url,init&&init.method)){
  const error=new Error(kind==='read'?'read-held-by-long-job':'write-held-by-long-job');error.v1Held=true;
  const user=realUserRead>0;
  queueMicrotask(()=>{try{realGateHeld(kind,user);}catch(_){}});
  return Promise.reject(error);
 }
 // a poll while a write is out: not sent, and no status line (the poll comes again; the write's own follow-up read is not held)
 if(kind==='read'&&realWriteHoldBlocks(url)){const error=new Error('read-held-by-write');error.v1Held=true;error.v1HeldBy='write';return Promise.reject(error);}
 return realNativeFetch.apply(this,arguments);
};
