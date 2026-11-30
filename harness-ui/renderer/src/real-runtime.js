// Local live-service additions; use only the repository's bound action offers.
// Renderer mode is not proof of account authentication or execution authority.
// Capabilities, limits and available action offers still come from the current project.
const liveReal = () => rt.meta?.kind === 'V7RuntimeConfiguration' || rt.meta?.evidence === 'own-account-live';
const savedRuntimeRender=render;
render=function(app){const keep=realScrollKeep(app);savedRuntimeRender(app);if(liveReal()){liveRestorePanels(app);realRuntimeChrome(app);if(typeof realHoldMount==='function')realHoldMount(app);realGrayWrites(app);}realScrollBack(app,keep);};
// A repaint replaces the page's DOM, which resets the scroll of the page and of the tables. The positions go back after it.
const REAL_SCROLL_BOXES='.ws-scroll,.live-table-scroll,.wiki-s1-list';
// Boxes are matched by what they are, not by position: the heading of their card and their class, with a count for twins.
function realScrollKeys(app){
 const seen=new Map();
 return Array.from(app.el.querySelectorAll(REAL_SCROLL_BOXES)||[],box=>{
  const head=box.closest?.('section,article,details')?.querySelector?.('h2,h3,summary')?.textContent||'';
  const base=(box.dataset?.scrollKey||'')+'|'+String(box.className)+'|'+head.trim().slice(0,60),n=(seen.get(base)||0)+1;seen.set(base,n);
  return {box,key:base+'#'+n};
 });
}
function realScrollKeep(app){try{return{y:window.scrollY||0,boxes:Object.fromEntries(realScrollKeys(app).map(({box,key})=>[key,box.scrollTop||0]))};}catch(_){return null;}}
function realScrollBack(app,keep){
 if(!keep)return;
 try{
  for(const {box,key} of realScrollKeys(app))if(keep.boxes[key]>0&&box.scrollTop!==keep.boxes[key])box.scrollTop=keep.boxes[key];
  if(keep.y>0&&window.scrollY!==keep.y&&typeof window.scrollTo==='function')window.scrollTo(0,keep.y);
 }catch(_){}
}
function realChromeStatus(){
 const p=rt.overview?.project,current=!!p&&p.project_ref===rt.ref,s=current?rt.overview.stage1:null,a=rt.atlas;
 const candidates=current?(s?.ledger?.counts?.works??(s?.ledger===null?0:'Unknown')):'Unknown';
 const delivered=current&&a?.project_ref===rt.ref&&a.input_version===p.input_version?(a.payload?.index?.papers?.length??'Unknown'):current&&!s?.delivery?.canonical_package?0:rl('待载入','Awaiting load');
 const outputs=current?new Set((rt.modelHistory?.actions||[]).map(j=>j.result||j).filter(j=>j.project_ref===rt.ref&&j.input_version===p.input_version&&j.brief_sha256===p.brief_sha256&&j.output_ref&&j.output_sha256).map(j=>j.output_ref)).size:'Unknown';
 return {project:current?rl('当前项目','Current project')+' · v'+p.input_version:rl('未选择项目','No project selected'),model:'Codex · '+realServiceLabels().model,counts:rl('候选','Candidates')+' '+candidates+' · '+rl('交付论文','Delivered papers')+' '+delivered+' · '+rl('保存输出','Saved outputs')+' '+outputs,footer:rl('当前项目的保存记录；运行状态与研究验收分别判断。','Saved records for the current project; execution status and research acceptance are assessed separately.')};
}
function realRuntimeChrome(app){
 const value=realChromeStatus(),sidebar=app.el.querySelector('.hs-sidebar-foot'),footer=app.el.querySelectorAll('.hs-footer span');
 if(sidebar)sidebar.innerHTML=`<strong>${rx(value.project)}</strong>${rx(value.model)}<br>${rx(value.counts)}`;
 if(footer[0])footer[0].textContent=value.footer;if(footer[1])footer[1].textContent=value.model;
}
const savedControls = liveControls;
const savedAssistant = liveAssistant;
const savedHeader = liveHeader;
const savedPost = livePost;
const savedResults = liveResults;
const savedModelOutputs = liveModelOutputs;
const savedOtherPage = otherPage;
const savedRefresh=liveRefresh;
// ---- Stale ledger state (gap 10). The ledger hash the page holds is rt.overview.stage1.ledger.state_sha256. It goes into
// the screening list, screening-detail and next-page paths and into every ledger-bound write body (realLedgerBody).
// A write made elsewhere changes it; the service then answers 409 and the page used to stay silent.
const REAL_STALE_READS=new Set(['stage1-library-ledger-state-stale','stage1-library-projection-stale','stage1-library-input-version-stale']);
let realRestating=null;
// The record under a selected paper is bound to the ledger hash, so a write makes it stale. The paper stays selected: its work_ref is
// kept here and the record is read again under the new hash after the next refresh (realRestorePaper).
function realSyncBasis(){if(rt.workflowBasis!==realBasis()){if(rt.paperDetail?.row?.work_id)rt.paperKeep={ref:rt.ref,work:rt.paperDetail.row.work_id,source:!!rt.sourceOffer};rt.paperDetail=null;rt.sourceOffer=null;rt.readingView=null;rt.coverageIndex=null;rt.workflowBasis=realBasis();}}
// Re-read only the overview (one request) so the next request carries the current hash.
function realRestate(ref=rt.ref){
 if(realRestating)return realRestating;
 return realRestating=(async()=>{
  const overview=await liveRequest(projectPath(ref,'overview'));
  if(ref!==rt.ref)return false;
  if(overview.project.project_ref!==ref)throw new Error('project-binding-mismatch');
  rt.overview=overview;realSyncBasis();realHoldSync();return true;
 })().finally(()=>{realRestating=null;});
}
// A read built from the current state: on a stale-state 409, re-read the state once and run it once more. Writes never come here.
async function realReadFresh(run){
 try{return await run();}
 catch(error){
  if(!REAL_STALE_READS.has(error?.message))throw error;
  if(await realRestate()===false)throw error;
  try{return await run();}catch(second){if(REAL_STALE_READS.has(second?.message))second.afterRetry=true;throw second;}
 }
}
async function realLoadLibrary(ref){
 return realReadFresh(async()=>{
  const p=rt.overview?.project,s=rt.overview?.stage1;
  if(!p||!s?.ledger)return null;
  const value=await liveRequest(projectPath(ref,`stage1/screening/${p.input_version}/${s.ledger.state_sha256}/0`));
  if(value.project_ref!==ref||value.input_version!==p.input_version)throw new Error('screening-project-binding-differs');
  return value;
 });
}
liveRefresh=async function(...args){
 // A refresh the gate would refuse is not started at all (nothing is cleared, nothing is sent). It is remembered: it runs when the hold
 // ends (realAutoRefreshWanted) or when the researcher confirms. Started by a click: the confirm box; started by the page: the status line.
 if(realGateBlocked()){
  realHeldRefresh=args;
  if(args[1]?.user===true)rt.refreshConfirm=true;else rt.autoReadHeld=true; // liveRefresh(ref, {user: true}): a click asked for it
  livePaint();return;
 }
 if(!args.length&&realHeldRefresh)args=realHeldRefresh;
 realHeldRefresh=null;rt.autoReadHeld=false;
 const before=rt.overview;
 // A refresh that was let through reads its whole set (overview, history, models, candidates...): the hold that its own overview may set up
 // must not cut that set in half.
 realReadDepth++;
 try{
  await savedRefresh(...args);
  try{await realRefreshDetails(rt.overview!==before);}finally{realWaitAfterRefresh();}
 }finally{realReadDepth--;}
};
async function realRefreshDetails(fresh=true){ // fresh: this refresh really replaced the overview (a refused or failed read leaves the old one, which settles nothing)
 if(!liveReal())return;
 realHistoryMerge();
 const ref=rt.ref,epoch=rt.epoch,p=rt.overview?.project,s=rt.overview?.stage1;
 realSyncBasis();if(fresh&&p&&p.project_ref===ref)realHoldSync();
 if(!rt.realPhasePinned&&s?.progress?.next_action?.phase_id){rt.phase=s.progress.next_action.phase_id;livePaint();}
 // the candidate pages the researcher had opened are read again (a refresh used to cut the list back to its first page)
 const keepRows=rt.library?.rows?.length||rt.libraryKeepRows||0;rt.libraryKeepRows=keepRows;
 rt.library=null;rt.libraryError=null;
 if(!p||!s?.ledger)return;
 try{
  const value=await realLoadLibraryPages(ref,keepRows);
  if(ref!==rt.ref||epoch!==rt.epoch)return;
  rt.library=value;rt.libraryKeepRows=0;livePaint();
  await realRestorePaper(ref,epoch);
  // a re-read skipped earlier (a write record was out, the page was busy) is tried on every refresh until it has run once
  if(ref===rt.ref&&epoch===rt.epoch&&rt.paperDetail?.row?.work_id&&realCurrent(rt.paperDetail))await realDraftReread(ref,rt.paperDetail.row.work_id);
 }catch(error){if(epoch===rt.epoch){rt.error=error.message;rt.libraryError={code:error.message,afterRetry:error.afterRetry===true};livePaint();}}
}
// First page under the current hash, then the following pages until as many rows are back as before (bounded; a failure keeps what was read).
async function realLoadLibraryPages(ref,target){
 let value=await realLoadLibrary(ref);
 if(!value)return value;
 const p=rt.overview.project,s=rt.overview.stage1;
 try{
  for(let n=0;n<50&&value.next_offset!==null&&value.next_offset!==undefined&&value.rows.length<target;n++){
   const page=await liveRequest(projectPath(ref,`stage1/screening/${p.input_version}/${s.ledger.state_sha256}/${value.next_offset}/${value.projection_sha256}`));
   if(page.project_ref!==ref||page.input_version!==p.input_version||page.projection_sha256!==value.projection_sha256||page.offset!==value.next_offset)break;
   value={...page,rows:[...value.rows,...page.rows]};
  }
 }catch(_){}
 return value;
}
// The paper that was selected before the write is selected again, read under the new record; one that is gone is dropped and the page says so.
async function realRestorePaper(ref,epoch){
 const keep=rt.paperKeep;
 if(!keep||keep.ref!==ref||rt.paperDetail||rt.paperLoading!=null||rt.paperError)return;
 const row=(rt.library?.rows||[]).find(item=>item.work_id===keep.work);
 if(!row){rt.paperKeep=null;rt.paperError={code:'paper-selection-gone',afterRetry:false,index:null};livePaint();return;}
 rt.paperLoading=row.index;livePaint();
 if(await realFetchPaperRecord(ref,epoch,row.index,true)!==true)return;
 rt.paperKeep=null;
 if(keep.source){try{await realRead('stage1/sources/works/'+encodeURIComponent(keep.work),'sourceOffer');}catch(_){}}
}
// A saved reading draft (one read-paper job of the model history) is read as the reading view, checked as the Host page does
// (web/projects.js openReadingDraft) and as project_stage1_claims.py _draft requires: the job is of this project, its current input
// version and brief, and (from a paper card) of that paper; what comes back is that job's draft. Otherwise no view is kept.
async function realReadDraft(row,work){
 const r=row?.result||row,p=rt.overview?.project;
 if(r?.operation!=='read-paper'||!r.output_ref)return false;
 if(!p||(r.project_ref!==undefined&&r.project_ref!==rt.ref)||r.input_version!==p.input_version||r.brief_sha256!==p.brief_sha256||(work!==null&&r.work_ref!==work))throw new Error('reading-draft-binding-differs');
 const ok=await realRead('stage1/reading/'+encodeURIComponent(r.output_ref),'readingView');
 if(ok&&(rt.readingView?.output_ref!==r.output_ref||rt.readingView?.draft_sha256!==r.reading_draft?.sha256)){rt.readingView=null;livePaint();throw new Error('reading-draft-binding-differs');}
 // the draft of the last save is shown again: 「刚才的保存已经完成」 is no longer needed (the saved spans stay marked)
 if(ok){realDraftKeepSettle();const k=realDraftKeep;if(k&&k.ref===rt.ref&&k.output_ref===r.output_ref&&!k.wait){k.done=false;k.failed=null;}}
 return ok;
}
// After a span or the notes of a draft are saved the ledger changes: the refresh drops the reading view (realSyncBasis) and reads the
// paper again (realRestorePaper). Then the draft is read once more by itself (realDraftReread), so the card shows which spans are
// saved instead of empty forms. The record is made before the write; whether it was saved is read from realLastPost, never guessed.
let realDraftKeep=null;
function realDraftKeepStart(view,tail,index){
 const same=realDraftKeep&&realDraftKeep.ref===rt.ref&&realDraftKeep.output_ref===view.output_ref;
 const k=same?realDraftKeep:{ref:rt.ref,work:view.work_id,output_ref:view.output_ref,saved:new Set(),done:false};
 k.wait={path:projectPath(rt.ref,tail),index,last:realLastPost};k.tried=false;k.failed=null;realDraftKeep=k;
}
// Saved: the reply's top-level status is 'saved' (stage1-claim: project_stage1_claims.py claim -> stage1._mutate receipt;
// stage1-reading-registry: project_stage1_records.py _register -> intake._perform, project_intake.py _receipt). A span the service
// says was already reviewed (409 stage1-claim-evidence-already-reviewed, project_stage1_claims.py _prepare) is marked saved too,
// but nothing changed, so the draft is not read again for it.
function realDraftKeepSettle(){
 const k=realDraftKeep,w=k?.wait;if(!w||realLastPost===w.last)return;
 if(realLastPost?.path===w.path&&realLastPost.ok&&realLastPost.value?.status==='saved'){if(w.index!==null)k.saved.add(w.index);k.done=true;}
 else if(realLastPost?.path===w.path&&!realLastPost.ok&&realLastPost.code==='stage1-claim-evidence-already-reviewed'&&w.index!==null)k.saved.add(w.index);
 k.wait=null;
}
// Reading notes saved in this page session, per draft (output_ref) or saved-source review (work_ref): after a 200 'saved', or after
// 409 saved-reading-entry-already-registered (project_stage1_records.py _register reserve: the entry is already in the registry).
// The notes form then says so and its save button stays disabled. Page session only: a reload forgets it.
const realNotesSaved=new Map();
let realNotesWait=null;
const realNotesKey=v=>v?(v.source_mode==='saved-source-review'?rt.ref+'|work|'+v.work_ref:rt.ref+'|draft|'+v.output_ref):'';
function realNotesStart(view){realNotesWait={key:realNotesKey(view),path:projectPath(rt.ref,'stage1/reading-review'),last:realLastPost};}
function realNotesSettle(){
 const w=realNotesWait;if(!w||realLastPost===w.last)return;
 if(realLastPost?.path===w.path&&realLastPost.ok&&realLastPost.value?.status==='saved')realNotesSaved.set(w.key,'saved');
 else if(realLastPost?.path===w.path&&!realLastPost.ok&&realLastPost.code==='saved-reading-entry-already-registered')realNotesSaved.set(w.key,'already');
 realNotesWait=null;
}
function realNotesSavedFor(view){realNotesSettle();return realNotesSaved.get(realNotesKey(view))||null;}
// The two "already saved" refusals are outcomes, not errors: the page error line (rt.error, set by livePost) is cleared for them.
const REAL_ALREADY_SAVED=new Set(['saved-reading-entry-already-registered','stage1-claim-evidence-already-reviewed']);
function realAlreadySavedSettle(before){realNotesSettle();realDraftKeepSettle();if(realLastPost!==before&&realLastPost&&!realLastPost.ok&&REAL_ALREADY_SAVED.has(realLastPost.code)&&rt.error===realLastPost.code){rt.error='';livePaint();}}
function realDraftSaved(view){realDraftKeepSettle();const k=realDraftKeep;return k&&view&&k.ref===rt.ref&&k.output_ref===view.output_ref?k.saved:new Set();}
// The card of this paper says the save went through while its draft is not shown (not read again yet, or the read could not be made).
function realDraftPending(work){realDraftKeepSettle();const k=realDraftKeep;return k&&k.done&&k.ref===rt.ref&&k.work===work?k:null;}
async function realDraftReread(ref,work){
 realDraftKeepSettle();const k=realDraftKeep;
 if(!k||!k.done||k.tried||k.ref!==ref||k.work!==work||rt.readingView)return;
 // a write record is out (this or another tab, real-gate.js realWriteHoldStart) or the page is busy: not now; the next refresh tries
 // again (realRefreshDetails), because tried is only set once the read is really sent
 if((typeof realWriteHoldActive==='function'&&realWriteHoldActive())||rt.busy||rt.pending||rt.workflowReading){livePaint();return;}
 k.tried=true;
 const row=(rt.modelHistory?.actions||[]).find(a=>(a.result||a).output_ref===k.output_ref);
 if(!row){k.failed='reading-draft-not-in-history';livePaint();return;}
 rt.workflowReading=true;
 try{if(await realReadDraft(row,work)!==true&&!rt.readingView)k.failed='reading-draft-read-overtaken';}
 catch(error){k.failed=error?.message||'reading-draft-read-failed';}
 finally{rt.workflowReading=false;livePaint();}
}
// The model history route gives 32 jobs a page, oldest first (project_model.py history; GET models/actions/{offset}, project_host.py
// HISTORY_ROUTE). A refresh reads the first page; pages read later (「读取更多 Codex 任务」) are kept here and put after it again on
// every refresh, without a job twice (job key). Where the next page starts comes from the job count of the fresh first page.
const realJobKey=a=>{const r=a?.result||a;return r?.key??r?.request_sha256??JSON.stringify(r);};
function realHistoryMerge(){
 const more=rt.historyMore,h=rt.modelHistory;if(!h||!more||more.ref!==rt.ref)return;
 const first=h.wsFirst||{actions:h.actions||[],next_offset:h.next_offset,job_count:h.job_count};
 const keys=new Set(first.actions.map(realJobKey)),extra=more.actions.filter(a=>!keys.has(realJobKey(a)));
 const end=Math.max(more.end,first.actions.length),count=Number.isInteger(first.job_count)?first.job_count:null;
 const next=count!==null?(count>end?end:null):(Number.isInteger(more.next_offset)?more.next_offset:null);
 rt.modelHistory={...h,wsFirst:first,actions:[...first.actions,...extra],next_offset:next};
}
async function realHistoryMore(offset){
 const h=rt.modelHistory,ref=rt.ref;if(!h||!Number.isInteger(offset)||offset<1||offset>9999)return;
 rt.workflowReading=true;
 try{
  const page=await realAsUser(()=>liveRequest(projectPath(ref,'models/actions/'+offset)));
  if(ref!==rt.ref)return;
  if(page?.project_ref!==ref||page.offset!==offset||!Array.isArray(page.actions))throw new Error('model-history-page-binding-differs');
  const first=(h.wsFirst?.actions||h.actions||[]).length,more=rt.historyMore;
  const before=more&&more.ref===ref&&offset>first&&more.end===offset?more.actions:[];
  rt.historyMore={ref,actions:[...before,...page.actions],end:offset+page.actions.length,next_offset:Number.isInteger(page.next_offset)?page.next_offset:null};
  realHistoryMerge();livePaint();
 }finally{rt.workflowReading=false;}
}
// The paper read was overtaken by a refresh (every 10 s while something runs): its answer is dropped, and the page says so.
function realPaperSuperseded(index){rt.paperLoading=null;rt.paperError={code:'paper-read-superseded',afterRetry:false,index};livePaint();}
function realLibrary(){
 const library=rt.library;
 if(!library?.rows?.length)return '';
 return `<section class="hs-panel live-files"><h3>${rl('已保存的检索候选','Saved search candidates')} · ${library.total}</h3><p>${rl('当前查询输出；尚未成为正式交付。来源、阅读与纳入决定仍需分别审阅。','Current query output; not a formal delivery. Source, reading and inclusion remain separate reviews.')}</p><div class="live-table-scroll"><table class="live-table"><thead><tr><th>${rl('论文','Paper')}</th><th>${rl('年份','Year')}</th><th>${rl('来源状态','Source')}</th><th>${rl('筛选状态','Screening')}</th></tr></thead><tbody>${library.rows.map(row=>`<tr><td><button class="hs-button" data-real-paper="${row.index}">${rx(row.title)}</button></td><td>${rx(row.year)}</td><td>${rx(row.source_status)}</td><td>${rx(row.screening_status)}</td></tr>`).join('')}</tbody></table></div>${library.next_offset!==null?realButton('library-next','读取更多候选','Load more candidates'):""}${rt.paperDetail?.project_ref===rt.ref?`<details open><summary>${rl('当前候选记录','Candidate record')}</summary><pre class="live-record">${rx(JSON.stringify(rt.paperDetail.row,null,2))}</pre></details>`:''}</section>`;
}
// The Wiki bootstrap identifies the renderer even if its first project read is refused.
function coldWikiSettingsRefused(){
 return rt.meta===null&&window.RESEARCH_PROJECTS?.wiki_v9===true&&[
  'credential-required','credential-rejected','origin-or-host-rejected','cross-site-rejected'
 ].includes(rt.error);
}
otherPage = function(app){
 if(app.page!=='settings'||(!liveReal()&&!coldWikiSettingsRefused()))return savedOtherPage(app);
 const diagnostic=connectionDiagnostics({ref:rt.ref,project:rt.overview?.project,models:rt.overview?.models,offers:rt.overview?.model_offers,error:rt.error,writeHeld:!!(rt.pending||rt.controlHeld)},Date.now());
 return liveHeader(app)+connectionDiagnosticsHtml(diagnostic,app.lang);
};
// The assembled shell owns this hook. Standalone Stage1 controls can load without it.
if(typeof v7AfterRender==='function'){
 const savedSettingsAfter=v7AfterRender;
 v7AfterRender=function(app){
  savedSettingsAfter(app);
  if(app.page!=='settings'||!coldWikiSettingsRefused()||!app.el.querySelector('[data-connection-diagnostics]'))return;
  const sidebar=app.el.querySelector('.hs-sidebar-foot');
  if(sidebar)sidebar.textContent=rl('项目读取失败','Project read failed','專案讀取失敗');
 };
}
livePost = async function(tail,body,ref=rt.ref){
  if(liveReal() && tail==='confirm') {
    // Consent is what the researcher ticked on the page (wsgScopeConsent), never derived from the launch limits.
    const limits=rt.meta.run_limits,ticked=typeof wsgScopeConsent==='function'?wsgScopeConsent():{external_search:false,public_source_read:false,browser_fallback:false};
    body={...body,
      resource_envelope:'Launch limits '+JSON.stringify(limits)+'; external search consent: '+(ticked.external_search?'yes':'no')+'; public source read consent: '+(ticked.public_source_read?'yes':'no')+'. No scoring or later-stage execution.',
      budgets:limits,consent:ticked};
  }
  const id=realActHintTake()||realActId(typeof v1Trigger==='function'?v1Trigger()?.control:null)||'tail='+tail;
  // livePost returns without a word while the page is busy or reading; the click must still be answered on the page.
  const stopTail=REAL_STOP_TAILS.includes(tail);
  if(stopTail&&!realStopGate(()=>realPostAgain(tail,body,ref)))return;
  if(realHoldActive()&&!stopTail&&tail==='models/native/answer'){rt.nativeHeld=true;realActNotSent(id,tail,'locked');return;} // not sent; the typed answer stays (rt.nativeDraft)
  if(rt.busy||rt.loading||rt.pending||rt.controlHeld||(realHoldActive()&&!stopTail)){realActNotSent(id,tail,'locked');return;}
  if(tail==='models/native/answer')rt.nativeHeld=false;
  const act=realActBegin(id,tail,body),seq=realPostSeq,before=realSig();
  await savedPost(tail,body,ref);
  if(realPostSeq===seq){realActEnd(act,{state:'not-sent',why:'guard'});livePaint();return;}
  const post=realLastPost;
  if(post.ok&&tail==='models/native/answer')rt.nativeDraft=null; // sent: the kept answers are done with
  // livePost keeps rt.pending for an answer it could not tie to the request: that is an unknown result, whatever the status code said
  // a restored owner needs no second tick: the confirmation belongs to this one restore
  if(post.ok&&tail==='stage1/query-restore-owner'&&apps[0]?.wikiS1)apps[0].wikiS1.wsOwnerOk=false;
  realActEnd(act,post.ok?{state:'done',outcome:rt.pending?'unknown':realOutcome(post.value),...(!rt.pending&&realOutcome(post.value)==='unsent'?{code:String(post.value.error?.code??post.value.error??'')}:{}),status:post.value&&typeof post.value==='object'?post.value.status:undefined,note:rt.pending?'':rt.error||''}:{state:'fail',code:post.code,kind:post.kind});
  if(post.ok&&!rt.pending&&rt.act===act&&act.outcome!=='unsent'&&(act.outcome==='dispatched'||act.outcome==='queued'||(realWaitingRows().length>0&&realSig()!==before)))realWaitStart(act,before);
  livePaint();
};
liveHeader = app => {
 let html=savedHeader(app).replace(rl('仓库离线 case · 非研究结论','Repository offline case · not research findings'),liveReal()?rl('真实调用验收 · 覆盖未完成','Live integration run · coverage incomplete'):rl('仓库离线 case · 非研究结论','Repository offline case · not research findings'));
 const pending=liveReal()&&(realQueryPending()||realQueryNextBackend());
 if(pending&&rt.error==='query-unreconciled-action')html=html.replace(/<div class="live-error" role="alert">[\s\S]*?<\/div>/,`<div class="live-callout" role="status">${rx(pending.message)}<p>${pending.queryJob?rl('后台正在保存查询记录，重复提交仍被阻止；这不代表查询或阶段已完成。','The backend is saving the query record; duplicate submission remains blocked. Neither the query nor the stage is complete.'):rl('下一来源仍须使用当前服务提供的操作；不会自动提交。','The next source still requires the current server-offered action; it is never submitted automatically.')}</p><details><summary>${rl('查看原始拒绝记录','Inspect original refusal')}</summary><pre class="live-record">${rx(rt.error)}</pre></details><button data-live-action="refresh" class="hs-button">${rl('刷新进度','Refresh progress')}</button></div>`);
 return html;
};
function realQueryPending(overview=rt.overview){
 const p=overview?.project,q=overview?.stage1?.query_execution,progress=overview?.stage1?.progress,b=progress?.binding,h=q?.query_history,row=h?.history?.at(-1);
 if(!p||p.project_ref!==rt.ref||!b||b.project_ref!==rt.ref||b.input_version!==p.input_version||b.revision!==p.revision||b.brief_sha256!==p.brief_sha256||progress.next_action?.phase_id!=='query'||progress.next_action?.reason!=='active-action'||p.status==='execution-unknown'||!['completed','running','dispatching'].includes(q?.status))return null;
 if(q.refusal&&q.refusal!=='query-unreconciled-action'||h?.project_ref!==rt.ref||h.input_version!==p.brief_sha256||row?.method!=='stage1/planned-query'||row.status!=='dispatching'||row.failure||row.offer?.project_ref!==rt.ref||row.offer.brief_sha256!==p.brief_sha256||row.offer.input_version!==p.brief_sha256)return null;
 const receipt=(rt.history?.actions||[]).findLast(r=>r.kind==='stage1-query-execute'&&r.project_ref===rt.ref&&r.query_action_key===row.client_key&&r.query_request_sha256===row.request_sha256);
 if(receipt?.status!=='saved'||receipt.query_status!=='dispatch-unobserved')return null;
 return {queryJob:row,queryReceipt:receipt,message:rl('查询执行中，等待保存回执','Query is executing; awaiting its saved receipt')};
}
function realQueryNextBackend(overview=rt.overview){
 const p=overview?.project,s=overview?.stage1,q=s?.query_execution,b=s?.progress?.binding,h=q?.query_history,offer=q?.query_offer,d=offer?.document,pending=s?.ledger?.pending_actions;
 if(!p||p.project_ref!==rt.ref||p.status==='execution-unknown'||!b||b.project_ref!==rt.ref||b.input_version!==p.input_version||b.revision!==p.revision||b.brief_sha256!==p.brief_sha256||s.progress.next_action?.phase_id!=='query'||s.progress.next_action?.reason!=='uncertain-action'||q?.status!=='completed'||q.refusal)return null;
 if(!offer?.offer_ref||!offer.offer_sha256||typeof d?.backend!=='string'||!d.backend||d.project_ref!==rt.ref||d.brief_sha256!==p.brief_sha256||d.input_version!==p.brief_sha256||!Array.isArray(pending)||pending.length!==1||pending[0]!==d.query_id)return null;
 if(h?.project_ref!==rt.ref||h.input_version!==p.brief_sha256||h.revision!==offer.revision||!h.history?.length||!h.history.every(r=>r.status==='completed'&&r.offer?.project_ref===rt.ref&&r.offer.brief_sha256===p.brief_sha256)||!h.history.some(r=>r.result?.query_id===d.query_id&&r.result.backend_result_id&&r.result.query_result_id===null))return null;
 return {queryNextOffer:offer,message:rl('已保存上一后端结果，等待同一查询的 '+d.backend+' 检索；各后端结束后生成候选','Previous backend result saved; awaiting '+d.backend+' for the same query. Candidates are produced after all backends finish.')};
}
function realBudget(){return rt.overview?.project?.settings?.budgets||rt.meta?.run_limits||null;}
function realQueryOwnerOffer(){
 const p=rt.overview?.project,s=rt.overview?.stage1,b=s?.progress?.binding,q=s?.query_execution,o=q?.owner_offer;
 if(!realActionEnvelope(s)||s.input_version!==p.input_version||b?.project_ref!==rt.ref||b.revision!==p.revision||b.input_version!==p.input_version||b.brief_sha256!==p.brief_sha256||q?.status!=='owner-reopen-required')return null;
 return typeof o?.offer_sha256==='string'&&/^[a-f0-9]{64}$/.test(o.offer_sha256)&&o.offer_ref==='project-query-owner-'+o.offer_sha256.slice(0,32)?o:null;
}
function realPlanImportReady(){
 const p=rt.overview?.project,s=rt.overview?.stage1,m=rt.overview?.models,q=s?.query_execution;
 return !!(!rt.busy&&!rt.loading&&!rt.pending&&p&&p.project_ref===rt.ref&&p.status!=='execution-unknown'&&p.intake_report?.necessary_clarification_complete===true&&p.plan===null&&s?.ledger===null&&['not-started','intake-not-ready'].includes(s.stage1_status)&&Array.isArray(m?.active_jobs)&&m.active_jobs.length===0&&(m.blocking_unknown_count??m.unknown_count??0)===0&&(!q||Array.isArray(q.jobs)&&q.jobs.length===0&&['permission-required','unavailable-or-stale','intake-prerequisite-required'].includes(q.status)&&q.execution_authorized!==true&&(!q.refusal||q.refusal==='intake-plan-not-ready')));
}
function realPlanDraftCurrent(){const p=rt.overview?.project,d=rt.planDraft;return !!(p&&d&&d.ref===rt.ref&&d.input_version===p.input_version&&d.revision===p.revision&&d.brief_sha256===p.brief_sha256);}
function realInitializationOffer(){
 const p=rt.overview?.project,s=rt.overview?.stage1,o=s?.initialization_offer;
 // stale-input can describe a retained older ledger; the offer must still bind the current compiled input.
 if(!realActionEnvelope(s)||!Number.isSafeInteger(p.input_version)||p.input_version<1||s.input_version!==p.input_version||
    p.status==='execution-unknown'||p.stage1_intake_ready!==true||!['not-started','stale-input'].includes(s.stage1_status)||s.ledger!==null||
    s.execution_authorized!==false||s.query_execution?.execution_authorized===true||
    p.plan?.execution_status!=='not-executed'||p.plan.brief_sha256!==p.brief_sha256)return null;
 const sha=value=>typeof value==='string'&&/^[a-f0-9]{64}$/.test(value);
 return o?.status==='ready-for-offline-ledger-initialization'&&o.execution_authorized===false&&
   o.project_id===p.project_id&&o.project_id===rt.ref&&o.input_version===p.input_version&&
   sha(o.brief_sha256)&&o.brief_sha256===p.brief_sha256&&
   sha(o.plan_manifest_sha256)&&o.plan_manifest_sha256===p.plan.manifest_sha256&&
   sha(o.offer_sha256)&&o.offer_ref==='stage1-init-'+o.offer_sha256.slice(0,32)?o:null;
}
function realInitializationControls(){
 const p=rt.overview?.project,s=rt.overview?.stage1;
 if(realActionEnvelope(s)&&s.input_version===p.input_version&&s.stage1_status==='offline-ledger-active'&&s.ledger?.valid===true){
  const saved=s.checkpoint?.current===true?rl('当前检查点已保存。',' The current checkpoint is saved.','目前檢查點已儲存。'):'';
  return `<p data-real-initialization-status role="status">${rl('Stage1 本地记录已初始化。','Stage1 local records initialized.','Stage1 本機紀錄已初始化。')}${saved}</p>`;
 }
 if(!realInitializationOffer())return '';
 return `<button type="button" class="hs-button" data-real-action="initialize" ${liveDisabled()}>${rl('初始化 Stage1 本地记录','Initialize Stage1 local records','初始化 Stage1 本機紀錄')}</button>
    <p>${rl('初始化会创建本地记录。检索和模型调用各自需要许可。','Initialization creates local records. Search and model calls require separate permission.','初始化會建立本機紀錄。檢索和模型呼叫各自需要許可。')}</p>`;
}
function realServiceLabels(){
 const m=rt.overview?.models,s=rt.overview?.stage1,q=s?.query_execution,source=s?.source_execution;
 const label=(actual,configured)=>typeof actual==='boolean'?(actual?rl('已注册，执行需许可','Registered; permission required'):rl('未接通','Unconnected')):configured===false?rl('未注册','Not registered'):configured===true?rl('启动时配置，当前状态未确认','Configured at startup; current state unconfirmed'):'Unknown';
 return {model:label(m?.authorization_available,rt.meta?.content_model_registered),query:label(s&&Object.hasOwn(s,'query_execution')?!!q:undefined,rt.meta?.query_runtime_registered),source:label(source?.runner_connected,s&&Object.hasOwn(s,'source_execution')&&source===null?false:rt.meta?.source_worker_requested)};
}
function realPlanningState(){
 const p=rt.overview?.project,m=rt.overview?.models;
 const current=!!(p&&m&&p.project_ref===rt.ref&&m.project_ref===rt.ref&&Number.isSafeInteger(p.revision)&&p.revision>=0&&m.revision===p.revision&&Number.isSafeInteger(p.input_version)&&p.input_version>=1&&m.input_version===p.input_version&&typeof p.brief_sha256==='string'&&/^[a-f0-9]{64}$/.test(p.brief_sha256)&&m.brief_sha256===p.brief_sha256);
 if(!current)return {current:false,allowed:false,blocking:null,failures:[]};
 const count=Object.hasOwn(m,'blocking_unknown_count')?m.blocking_unknown_count:m.unknown_count;
 const blocking=Number.isSafeInteger(count)&&count>=0?count:null;
 const failures=(Array.isArray(m.jobs)?m.jobs:[]).filter(j=>j?.project_ref===rt.ref&&j.input_version===p.input_version&&j.brief_sha256===p.brief_sha256&&typeof j.failure==='string'&&j.failure).map(j=>({operation:j.operation,status:j.status,failure:j.failure}));
 return {current:true,allowed:blocking===0,blocking,failures};
}
function realPlanningBlockMessage(state=realPlanningState()){
 return state.blocking>0?rl('模型任务仍有未确认结果。检查原任务，不重发；原记录与已预留额度保留。','A model task still has an unconfirmed outcome. Inspect the original task; do not resend. Original records and reserved usage are retained.','模型任務仍有未確認結果。檢查原任務，不重發；原紀錄與已預留額度保留。'):rl('当前项目的模型阻挡状态尚未确认。请刷新并检查原任务，不重发。','The current project model blocking state is unconfirmed. Refresh and inspect the original task; do not resend.','目前專案的模型阻擋狀態尚未確認。請重新整理並檢查原任務，不重發。');
}
function realPlanningFailure(){
 const state=realPlanningState();if(state.allowed)return '';
 return `<div class="live-error" data-v7-planning-block role="status"><p>${rx(realPlanningBlockMessage(state))}</p><p>${rl('未确认阻挡任务数','Blocking unknown tasks','未確認阻擋任務數')}: ${rx(state.blocking)}</p>${state.failures.length?`<details open><summary>${rl('后台原始错误','Original backend failure','後端原始錯誤')}</summary><pre class="live-record">${rx(JSON.stringify(state.failures,null,2))}</pre></details>`:''}</div>`;
}
function realControls(){
  const jobs=rt.overview?.models?.jobs||[];
  const offers=realModelOffers();
  const offer=offers.find(o=>o.available && o.operation==='plan-search');
  const q=rt.overview?.stage1?.query_execution;
  const budget=realBudget(),savedBudget=!!rt.overview?.project?.settings?.budgets;
  const remaining=Math.max(0,(rt.overview?.project?.settings?.budgets?.model_calls||0)-(rt.overview?.models?.calls_reserved||0));
  const planning=realPlanningState();
  return `<section class="live-callout"><strong>${rl('真实 Harness 操作','Live Harness operations')}</strong>
    <p>Codex ${rx(rt.meta.model)} · Harness ${rx(rt.meta.harness_head?.slice(0,8))}</p>
    <p>${savedBudget?rl('当前项目已保存额度','Current project saved limits'):rl('新项目启动额度 · 尚未保存','New-project startup limits · not yet saved')}: ${rx(budget?.model_calls)} ${rl('次模型','model calls')} · ${rx(budget?.search_calls)} ${rl('次查询','queries')} · ${rx(budget?.source_reads)} ${rl('份公开来源','public sources')}。${rl('每一步单独执行；不会自动进入 Stage2。','Explicit steps; no automatic Stage2.')}</p>
    ${realInitializationControls()}
    ${realPlanningFailure()}
    <button class="hs-button" data-real-action="authorize-plan" ${remaining&&planning.allowed?liveDisabled():'disabled'}>${rl('授权一次查询规划','Authorize one planning call')}</button>
    <button class="hs-button hs-button-primary" data-real-action="plan" ${offer&&planning.allowed?liveDisabled():'disabled'}>${rl('运行 Codex 查询规划','Run Codex planning')}</button>
    ${[['query-authorize','authorization_offer','授权已保存查询'],['query-bootstrap','bootstrap_offer','准备查询运行'],['query-execute','query_offer','执行当前查询']].map(([action,key,label])=>`<button class="hs-button" data-real-action="${action}" ${q?.[key]?liveDisabled():'disabled'}>${rx(label)}</button>`).join('')}
    ${realQueryOwnerOffer()?`<button class="hs-button" data-real-action="query-restore-owner" ${liveDisabled()}>${rl('恢复已保存运行','Resume saved run')}</button><p><small>${rl('只恢复已保存运行的控制权与历史，不执行查询、不调用模型；下一步仍需单独操作。','Restore control and history for the saved run only. This performs no query or model call; subsequent actions remain explicit.')}</small></p>`:''}
    <p>${rl('当前任务','Current jobs')}: ${jobs.map(j=>rx(j.operation+' · '+j.status)).join(' / ')||rl('尚未调用','No calls yet')}</p>
    ${rt.modelHistory?.actions?.some(a=>(a.result||a).operation==='plan-search'&&(a.result||a).output_ref)?`<button class="hs-button" data-real-action="review-plan">${rl('审阅已保存规划','Review saved plan')}</button>`:''}
    ${rt.overview?.project?.intake_report?.necessary_clarification_complete===true&&rt.overview.project.plan===null?`<button class="hs-button" data-real-action="import-plan" ${realPlanImportReady()?'':'disabled'}>${rl('导入已有规划（不调用模型）','Import an existing plan (no model call)')}</button>`:''}
    ${realPlanDraftCurrent()?`<details open><summary>${rt.planDraft.mode==='reviewed-import'?rl('审阅导入规划 · 不调用模型','Review imported plan · no model call'):rl('规划修订 · 不覆盖模型原文','Plan revision · original output retained')}</summary><p>${rt.planDraft.mode==='reviewed-import'?rl('粘贴并审阅已有规划 JSON。这是审阅导入，不是当前项目的新模型输出；原项目模型原文与 hash 保持保存。','Paste and review existing plan JSON. This is a reviewed import, not a new model output for this project; the original project output and hash remain saved.'):''}${rl('修订会单独保存并由原有 Harness 编译器校验。此操作不执行检索。','Revision is separately saved and validated by the existing Harness compiler. This does not run searches.')}</p><label>${rl('规划 JSON','Plan JSON')}<textarea data-real-plan rows="10" ${liveDisabled()}>${rx(rt.planDraft.text)}</textarea></label><button class="hs-button" data-real-action="compile-plan" ${rt.planDraft.mode==='reviewed-import'&&!realPlanImportReady()?'disabled':liveDisabled()}>${rl('保存并校验修订','Save and validate revision')}</button></details>`:''}
    ${realSavedActions()}
  </section>`;
}
liveControls = function(app){let html=savedControls(app);if(!liveReal())return html;
  const services=realServiceLabels();
  html=html.replace(/<div class="live-capabilities">[\s\S]*?<\/div>/,`<div class="live-capabilities">Codex: ${rx(services.model)} · ${rl('查询','Queries')}: ${rx(services.query)} · ${rl('来源','Sources')}: ${rx(services.source)}。${rl('实际结果以保存记录为准；Stage2 自动执行未接通。','Saved records determine outcomes; automatic Stage2 is unconnected.')}</div>`);
  return app.stage===1?html.replace('<div class="lp-ops-body">','<div class="lp-ops-body">'+realControls()):html;
};
liveAssistant = function(app){let html=savedAssistant(app);if(!liveReal())return html;
  html=html.replaceAll(rl('真实模型未连接','Live model unconnected'),app.stage===1?'Codex · '+realServiceLabels().model:rl('Stage2 Codex 会话未接通','Stage2 Codex session unconnected','Stage2 Codex 會話未接通'));
  if(app.stage===1&&rt.tab==='chat')html=html.replace('<div class="v7-assistant-body">','<div class="v7-assistant-body"><p class="live-callout">'+rl('这里查看保存输出、答复当前任务的问题，并在服务提供许可时发起针对已保存输出的补充问答。讨论不会修改文献包、人工审阅决定或阶段状态。','Inspect saved outputs, answer current task questions, and ask about saved outputs when the service offers permission. Discussion does not change literature packages, human review decisions or stage status.')+'</p>'+realNativeControl(app)+(typeof realRetirementPanel==='function'?realRetirementPanel(app):'')+realFollowup(app));
  return html;
};
liveModelOutputs = function(){if(!liveReal())return savedModelOutputs();
  const actions=rt.modelHistory?.actions||[];
  return `<details class="live-model-history" open><summary>${rl('Codex 实际任务与保存输出','Actual Codex tasks & saved outputs')} · ${actions.length}</summary>${actions.map((a,i)=>{const r=a.result||a;return `<article class="live-detail-block"><strong>${rx(r.operation||a.operation)} · ${rx(r.status||a.status)}</strong>${r.followup?`<p>${rl('补充问题','Follow-up question')}: ${rx(r.followup.question)}</p><small>${rl('针对输出','Target output')}: ${rx(r.followup.target_output_ref)}</small>`:""}<pre class="live-record">${rx(r.output_preview||r.failure||a.failure||'尚无模型输出')}</pre>${r.output_ref&&r.output_sha256?`<button class="hs-button" data-real-output="${i}">${rl('查看完整保存输出','Read complete saved output')}</button>`:''}${r.operation==='read-paper'&&r.output_ref?realButton('reading-draft','审阅已保存阅读输出','Review saved reading output',true,i):''}</article>`;}).join('')}${rt.modelOutput && rt.modelOutput.ref===rt.ref?`<p><small>SHA256 · ${rx(rt.modelOutput.sha)}</small></p><pre class="live-record">${rx(rt.modelOutput.text)}</pre>`:''}</details>`;
};
liveResults = function(app){const html=savedResults(app);if(!liveReal()||app.stage!==1)return html;
  const report=rt.meta.acceptance_report&&rt.meta.acceptance_report.project_ref===rt.ref?`<details class="hs-panel live-files"><summary>${rl('历史验收记录 · 当前状态见运行反馈','Historical acceptance record · current status is in progress')}</summary><pre class="live-record">${rx(JSON.stringify(rt.meta.acceptance_report,null,2))}</pre></details>`:'';
  return html.replace('<div class="lp-result-body">','<div class="lp-result-body">'+report+'<section class="hs-panel live-files">'+liveModelOutputs()+'</section>'+realLibrary()+realPaperActions()+realReadingReview());
};
const savedReason=liveReason;
liveReason = reason => {
 const messages={'reading-registration-required':['请完成当前文献的阅读审阅登记','Review and register the current saved reading notes'],'plan-required':['等待运行查询规划','Awaiting query planning'],'uncertain-action':['操作结果需检查；原始失败已保留','Inspect the operation outcome; original failure retained'],'unknown-state':['阶段状态未确认，已有记录可在下方查看','Stage state unconfirmed; inspect the saved records below']};
 return liveReal()&&messages[reason]?rl(...messages[reason]):savedReason(reason);
};
// Reads one paper's record (a GET). restore=true: the read belongs to a refresh, not to a click, so being overtaken is silent (the next refresh restores again).
function realPaperLost(index,restore){if(restore){rt.paperLoading=null;livePaint();}else realPaperSuperseded(index);return false;}
async function realFetchPaperRecord(ref,epoch,index,restore){
 const fetchDetail=()=>{const p=rt.overview.project,s=rt.overview.stage1,l=rt.library;const get=()=>liveRequest(projectPath(ref,`stage1/screening-detail/${p.input_version}/${s.ledger.state_sha256}/${l.projection_sha256}/${index}`));return restore?get():realAsUser(get);}; // a click on a paper asked for it; a restore did not
 try{
  let value;
  try{value=await fetchDetail();}
  catch(error){
   // The ledger changed since the page read it: read the state again, reload the list under the new hash, ask once more.
   if(!REAL_STALE_READS.has(error?.message))throw error;
   await realRestate(ref);if(ref!==rt.ref)return false;if(epoch!==rt.epoch)return realPaperLost(index,restore);
   rt.library=await realLoadLibrary(ref);if(ref!==rt.ref)return false;if(epoch!==rt.epoch)return realPaperLost(index,restore);
   if(!rt.library)throw error;
   try{value=await fetchDetail();}catch(second){if(REAL_STALE_READS.has(second?.message))second.afterRetry=true;throw second;}
  }
  if(ref!==rt.ref)return false;if(epoch!==rt.epoch)return realPaperLost(index,restore);if(value.project_ref!==ref)throw new Error('candidate-project-binding-differs');rt.paperDetail=value;rt.paperLoading=null;livePaint();return true;
 }catch(error){if(ref===rt.ref){rt.error=error.message;rt.paperError={code:error.message,afterRetry:error.afterRetry===true,index};rt.paperLoading=null;rt.paperKeep=null;livePaint();}return false;}
}
document.addEventListener('click',async e=>{
  const paperButton=e.target.closest('[data-real-paper]');
  if(paperButton&&liveReal()){
   // a reading view of the same paper is kept (a draft names it by work_id, a saved-source review by work_ref); any other is dropped
   e.preventDefault();const ref=rt.ref,epoch=rt.epoch,index=paperButton.dataset.realPaper,same=rt.library?.rows?.find(r=>String(r.index)===String(index))?.work_id;realDraftKeepSettle();if(realDraftKeep&&realDraftKeep.work!==same){realDraftKeep.done=false;realDraftKeep.failed=null;}if(!same||(rt.readingView?.work_id??rt.readingView?.work_ref)!==same)rt.readingView=null;rt.sourceOffer=null;rt.paperDetail=null;rt.paperError=null;rt.paperKeep=null;rt.paperLoading=index;livePaint();
   await realFetchPaperRecord(ref,epoch,index,false);return;
  }
  const outputButton=e.target.closest('[data-real-output]');
  if(outputButton){e.preventDefault();const ref=rt.ref,epoch=rt.epoch,r0=rt.modelHistory.actions[Number(outputButton.dataset.realOutput)],r=r0.result||r0;let text='',offset=0;try{for(let n=0;n<32;n++){const part=await liveRequest(projectPath(ref,`models/outputs/${r.output_ref}/${offset}`));if(ref!==rt.ref||epoch!==rt.epoch)return;if(part.project_ref!==ref||part.output_ref!==r.output_ref||part.output_sha256!==r.output_sha256||part.offset!==offset)throw new Error('model-output-binding-mismatch');text+=part.text;if(part.next_offset===null)break;offset=part.next_offset;}rt.modelOutput={ref,sha:r.output_sha256,text};livePaint();}catch(err){rt.error=err.message;livePaint();}return;}
  const b=e.target.closest('[data-real-action]');if(!b||!liveReal())return;
  e.preventDefault();e.stopImmediatePropagation();const action=b.dataset.realAction;realActHintSet(realActId(b));
  if(action==='initialize'){
   if(apps[0].stage!==1||liveDisabled())return;
   const o=realInitializationOffer();
   if(o)return livePost('stage1/initialize',{...liveBound(),offer_ref:o.offer_ref,offer_sha256:o.offer_sha256,confirmed:true});
   return;
  }
  if(action==='import-plan'){
   if(!realPlanImportReady())return;
   const p=rt.overview.project;rt.planDraft={ref:rt.ref,revision:p.revision,input_version:p.input_version,brief_sha256:p.brief_sha256,mode:'reviewed-import',text:''};livePaint();return;
  }
  if(action==='review-plan'){
   const row=rt.modelHistory.actions.findLast(a=>(a.result||a).operation==='plan-search'&&(a.result||a).output_ref),r=row.result||row,ref=rt.ref,epoch=rt.epoch;let offset=0,text='';
   try{for(let n=0;n<32;n++){const part=await liveRequest(projectPath(ref,`models/outputs/${r.output_ref}/${offset}`));if(epoch!==rt.epoch||ref!==rt.ref)return;if(part.project_ref!==ref||part.output_sha256!==r.output_sha256||part.offset!==offset)throw new Error('plan-output-binding-differs');text+=part.text;if(part.next_offset===null)break;offset=part.next_offset;}rt.planDraft={ref,revision:rt.overview.project.revision,input_version:rt.overview.project.input_version,brief_sha256:rt.overview.project.brief_sha256,mode:'saved-model-output',output_sha256:r.output_sha256,text};livePaint();}catch(error){rt.error=error.message;livePaint();}return;
  }
  if(action==='compile-plan'){
   if(!realPlanDraftCurrent()||rt.busy||rt.loading||rt.pending||rt.planDraft.mode==='reviewed-import'&&!realPlanImportReady())return;
   try{const text=document.querySelector('[data-real-plan]').value,request=JSON.parse(text);rt.planDraft.text=text;await livePost('compile',{...liveBound(),request,as_of:new Date().toISOString().slice(0,10)});}catch(error){rt.error=error.message;realActNotSent(realActId(b),'compile','invalid',error.message);}return;
  }
  if(['authorize-plan','plan'].includes(action)&&!realPlanningState().allowed){rt.error=realPlanningBlockMessage();livePaint();return;}
  if(action==='authorize-plan'){const words=realResearcherWords('authorize-plan');if(!words)return;const ok=realCanSend();await livePost('models/authorize',{...liveBound(),operation:'plan-search',user_input:words,confirmed:true});realReasonDone('authorize-plan',ok);return;}
  if(action==='plan'){const o=realModelOffers().find(o=>o.available&&o.operation==='plan-search');if(o)return livePost('models/actions',{...liveBound(),offer_ref:o.offer_ref,offer_sha256:o.offer_sha256,confirmed:true});}
  if(action.startsWith('query-')){const q=rt.overview.stage1.query_execution;const o=action==='query-restore-owner'?realQueryOwnerOffer():q?.[{'query-authorize':'authorization_offer','query-bootstrap':'bootstrap_offer','query-execute':'query_offer'}[action]];if(!o){realActNotSent(realActId(b),'stage1/'+action,'offer-missing');return;}const body={...liveBound(),offer_ref:o.offer_ref,offer_sha256:o.offer_sha256,confirmed:true};if(action==='query-authorize'){const words=realResearcherWords('query-authorize');if(!words)return;body.user_input=words;}const ok=realCanSend(),sent=await livePost('stage1/'+action,body);if(action==='query-authorize')realReasonDone(action,ok);return sent;}
},true);

// ---- One feedback record for every write click (gaps 9, 13, 15, 18): rt.act = {id, ref, tail, state, ...}.
// state: busy (request sent) | done | fail | not-sent (the click did not send anything). The V1 page draws it next to the
// button (wsActSlot in wiki-stage1-ops.js). Slow requests (a busy Host takes 40-47 s) get a second line after 10 s.
const realActSlowMs=10000;
let realActHint=null,realActTimer=null,realPostSeq=0,realReqSeq=0,realLastPost=null;
function realActId(control){
 const get=name=>control?.getAttribute?.(name);
 for(const name of ['data-v7-workflow','data-real-action','data-live-action','data-ws-confirm']){const value=get(name);if(value!==null&&value!==undefined)return name.slice(5)+'='+value;}
 return control?.hasAttribute?.('data-ws-advance')?'ws-advance':'';
}
function realActHintSet(id){realActHint=id?{id,at:Date.now()}:null;}
function realActHintPeek(){return realActHint&&Date.now()-realActHint.at<=400?realActHint.id:'';}
function realActHintTake(){const id=realActHintPeek();realActHint=null;return id;}
function realActSet(act){clearTimeout(realActTimer);rt.act=act;return act;}
function realActBegin(id,tail,body){
 const act=realActSet({id,ref:rt.ref,tail,state:'busy',slow:false,t0:Date.now(),decision:body?.decision,work:body?.work_ref,operation:typeof body?.operation==='string'?body.operation:undefined});
 realActTimer=setTimeout(()=>{if(rt.act===act&&act.state==='busy'){act.slow=true;livePaint();}},realActSlowMs);
 return act;
}
function realActEnd(act,fields){if(rt.act===act)clearTimeout(realActTimer);Object.assign(act,fields);return rt.act===act;}
// The click sent nothing: say so on the page. why: locked | offer-missing | record-not-current | reason-required | invalid | guard
// A record that is waiting for its result is never replaced: the request is out, and a note that says "not sent" would be false.
// The extra click is only counted on it (act.again), and the result of the request is what the page shows in the end.
function realActNotSent(id,tail,why,detail){
 if(rt.act&&rt.act.state==='busy'&&rt.act.ref===rt.ref){rt.act.again=(rt.act.again||0)+1;livePaint();return;}
 realActSet({id,ref:rt.ref,tail,state:'not-sent',why,detail:detail||'',t0:Date.now()});livePaint();
}
async function realActRun(id,tail,run){
 const act=realActBegin(id,tail);livePaint();
 try{const value=await run();realActEnd(act,value===false?{state:'fail',kind:'read',code:'read-discarded'}:{state:'done',outcome:'confirmed'});livePaint();return value;}
 catch(error){realActEnd(act,{state:'fail',code:error?.message,kind:error?.status>=400&&error?.status<500?'refused':'read'});livePaint();throw error;}
}
// What a 2xx answer really says. "saved" is only claimed when the service has committed (intake receipts carry status "saved" only
// after the commit, project_intake.py _intent). Classes: confirmed = committed result; accepted = taken in, not finished;
// queued = put in a queue, not started (sources/execute job_status "queued"); dispatched = handed to the worker, result still to come
// (query-execute query_status "dispatch-unobserved" inside a saved receipt: the normal moment right after the worker starts);
// unknown = the service itself says it cannot tell. The table of response shapes is pinned in test_wiki_v1_write_feedback.cjs.
const REAL_UNKNOWN=new Set(['execution-unknown','failed-or-unknown','dispatch-unobserved']);
const REAL_ACCEPTED=new Set(['running','intent-recorded','dispatching','bootstrap-queued','submitted','in_progress','content-review-pending']);
const REAL_CONFIRMED=new Set(['saved','completed','authorized','plan-validated-not-executed','permission-saved-not-executed','owner-restored-history-only','known-unsent','refused-known-unsent','result-observed']);
function realOutcome(value){
 if(!value||typeof value!=='object')return 'accepted';
 if(value.result_unknown===true||value.outcome==='unknown'||value.outcome==='result-unknown')return 'unknown';
 // The service says it refused before sending (the query-ledger capacity gate): the work was definitely not sent, so it is neither saved nor unknown.
 if(value.status==='refused-known-unsent'||value.outcome==='refused-known-unsent')return 'unsent';
 // model_status: models/actions answers status "saved" with model_status "queued" (project_model.py:1859-1862): handed to the worker, not done
 const names=[value.status,value.query_status,value.source_status,value.job_status,value.model_status,value.outcome].filter(x=>typeof x==='string');
 if(value.status==='saved'&&names.includes('dispatch-unobserved'))return 'dispatched';
 if(names.some(x=>REAL_UNKNOWN.has(x)))return 'unknown';
 if(names.includes('queued'))return 'queued';
 if(value.pending===true||names.some(x=>REAL_ACCEPTED.has(x)))return 'accepted';
 return names.some(x=>REAL_CONFIRMED.has(x))?'confirmed':'accepted';
}
// ---- Long jobs and the backend lock. GET /overview (project_host.py overview) holds the project store lock, projects._lock, for the whole
// read (10-45 s on the real data). The lock belongs to the whole Host process, not to one project. Every other project GET takes the same
// lock: history (project_intake.py:852), models/actions and models read (project_model.py:1128), stage1/stage2/contract views
// (project_host.py:505, 608, 920), harness-record (project_harness_record.py:433/444, through stage1_view), the project list and read
// (project_intake.py:159, 807), the source and query reads (project_stage1_source_service.py:1130, project_stage1_queries.py:191), the
// progression read (wiki_project_progression.py:173) and chat state (harness_chat_tools context -> projects.read). No read avoids it.
// What the page does about it is this table, and only this table: when the backend lock is fixed, change the rows.
//   mode "every": the timer reads /overview at most once per `seconds`, and stops when the overview shows no such job any more.
//   mode "hold":  no project GET is sent from this page until the job's own limit (see realHoldLimit), unless the researcher confirms
//                 in the page's confirm box; at the limit one read, then at most one a minute while the overview still shows the job.
// Several kinds in flight: the strictest row wins (one hold row and nothing is read). The same table decides whether a write that has
// just started such a job is followed by a read (it is not: realLongDispatch). Ordinary writes (scope, screening) read at once, and
// are greyed out while a hold row is in flight (realGrayWrites, wsLock).
const REAL_LONG_POLICY={
 // Prepare-query-run. #584 (mainline) counts a bootstrap worker's waits for the intake lock separately, capped at 30 s per job
 // (project_stage1_queries.py BOOTSTRAP_LOCK_WAIT_CAP_SECONDS); the worker takes the lock at least three times (:773, :808, :874). A read every
 // 30 s that meets two long overview reads (up to 45 s each) uses the whole 30 s allowance, so 75 s (between 60 and 90). Real run: about 2 minutes.
 bootstrap:{mode:'every',seconds:75},
 // Executing the planned query. Real run: about 3 minutes per query until the observation is saved; page reads during that time caused no failure.
 query:{mode:'every',seconds:30},
 // Source fetch. The job's guard waits only 2 s for the lock (portable_source_worker_profile.py guard_timeout_seconds=2); losing the race
 // poisons source fetching for the whole Host (the backend fix is not merged).
 source:{mode:'hold'},
 // Codex reading (analyze-full-paper and other model runs, not plan-search): same lock, same guard exposure as the source fetch; hold.
 reading:{mode:'hold'},
 // The parse that follows a source fetch (job.followup.status processing-intent, then parser-observation-saved; source-core-registered ends it,
 // execution-unknown is a failure). It runs under the original fetch deadline (followup.original_deadline_utc, project_source_saved_pipeline.py:36-60,
 // :151) and its guard takes the intake lock again at :126, :198 and :519 (wall check under `with intake._lock`), so it is exposed like the fetch.
 sourceFollowup:{mode:'hold'},
 // A job in flight whose kind the page cannot tell (a model job whose models.jobs row is missing, or an operation the page does not know):
 // treated as the strictest kind, and the hold bar says so.
 unknown:{mode:'hold'},
 // Stage 1 batch reading: the background continuation (progression status 'running', cc/stage1-run-grant-background-20261129,
 // wiki_project_progression.py:344). It is a reading job: every step it takes is a model reading, a source fetch or its parse, run on the
 // Host with the same 2 s source guard, and it takes the intake lock for each step's snapshot (wiki_project_progression_http.py:443, under
 // host.projects._lock). The page learns of each fetch it starts only from the next overview, and that overview read is the exposure, so
 // the whole run is held. Only the progression status read itself goes out during it (real-gate.js realBatchStatusRead): the backend skips
 // the ledger replay while a run is live (wiki_project_progression_http.py:479-483) and the page needs it to see the run end.
 // Limit: the grant's expires_at (the run stops at deadline-exhausted, :447-450), re-checked like any hold.
 batch:{mode:'hold'}
};
// The values below are the backend's; fixtures/long_job_shapes.json holds the shapes and test_long_job_shapes.py checks them against the code.
const REAL_FOLLOWUP_ACTIVE=['processing-intent','parser-observation-saved']; // project_source_saved_pipeline.py:149, :186 (final: source-core-registered :281, execution-unknown :299)
const REAL_SOURCE_ACTIVE=['intent-recorded','queued','dispatching']; // project_stage1_source_service.py:752, :779, :961 (an unowned unsettled job reads execution-unknown, :1115)
const REAL_MODEL_ACTIVE=['intent-recorded','queued','running']; // project_model.py:1830, :1859, :1979 (terminal: TERMINAL :87-93)
const REAL_MODEL_OPERATIONS=['suggest-topic','plan-search','read-paper','read-full-paper','analyze-full-paper','stage1-automatic-review']; // project_model.py:57 OPERATIONS
const REAL_BOOTSTRAP_ACTIVE=['dispatch-unobserved','dispatching']; // project_stage1_queries.py:480, :792 (then completed / execution-unknown / refused-known-unsent)
const REAL_QUERY_ACTIVE=['dispatch-unobserved','dispatching']; // planned_queries.py:695, :735 (then completed / execution-unknown); stage1_status 'query-action-'+status, project_stage1.py:206
const REAL_LONG_ACTIVE=[...new Set([...REAL_SOURCE_ACTIVE,...REAL_MODEL_ACTIVE])];
// Limits of a hold job. Source: the job's own timeout, min(offer limits.timeout_seconds, grant expires_at - now) (project_stage1_source_service.py:656);
// the offer's value is read from the page's source offer when it has one, else the profile default 60 s (portable_source_worker_profile.py:24; the
// profile allows 1..300 at :53, and the service does not show the value in use, so it is marked as an estimate). Reading: started_at +
// reservation_seconds of the job (project_model.py _public_job). The service shows neither the source job's start nor its deadline_at, so a
// source job first seen in an overview is held for the full timeout from that moment. HOLD_GRACE_S covers clock and scheduling slack.
const REAL_SOURCE_TIMEOUT_S=60,REAL_HOLD_GRACE_S=10,REAL_HOLD_FALLBACK_S=300,REAL_HOLD_RECHECK_S=60;
let realLastOverviewAt=0,realReadDue=false,realLongLocal=null,realDispatchedHere=false,realHeldRefresh=null;
// realHolds (key -> {ref, kind, until (ms), estimated, origin: 'dispatch'|'overview', afterRead}), its storage and the fetch gate live in
// real-gate.js, the first module of the bundle.
function realUnixSeconds(value){return typeof value==='number'&&Number.isFinite(value)?value:typeof value==='string'&&Number.isFinite(Date.parse(value))?Date.parse(value)/1000:null;}
function realSourceTimeout(){const t=rt.sourceOffer?.document?.limits?.timeout_seconds;return Number.isFinite(t)&&t>0?{seconds:t,estimated:false}:{seconds:REAL_SOURCE_TIMEOUT_S,estimated:true};}
// The long jobs the overview shows: [{kind, key, until (ms | null: first seen now), estimated}]
function realLongJobs(){
 const s=rt.overview?.stage1,m=rt.overview?.models,out=[],now=Date.now(),se=s?.source_execution;
 // follow-up of a source fetch: held until the original fetch deadline the service puts in followup.original_deadline_utc. A saved observation
 // without a follow-up yet is waiting for the pipeline only when the service has one (source_saved_pipeline_registered,
 // project_stage1_source_service.py:1174-1178); without a pipeline the observation is the end.
 for(const j of Object.values(se?.jobs||{})){
  const f=j.followup,running=f&&REAL_FOLLOWUP_ACTIVE.includes(f.status),pending=j.status==='source-observation-saved'&&!f&&se.source_saved_pipeline_registered===true;
  if(!running&&!pending)continue;
  const deadline=realUnixSeconds(f?.original_deadline_utc);
  out.push({kind:'sourceFollowup',key:'sourceFollowup:'+j.key,until:deadline!==null?deadline*1000+REAL_HOLD_GRACE_S*1000:null,estimated:deadline===null});
 }
 for(const j of Object.values(se?.jobs||{}))if(REAL_SOURCE_ACTIVE.includes(j.status)){
  const t=realSourceTimeout(),grant=realUnixSeconds(se.grants?.[j.grant_ref]?.expires_at),own=now+(t.seconds+REAL_HOLD_GRACE_S)*1000;
  out.push({kind:'source',key:'source:'+j.key,until:grant!==null&&grant*1000<own?Math.max(now,grant*1000):own,estimated:t.estimated});
 }
 // models.jobs (a list, the last 32 jobs, project_model.py:1144) carries operation, started_at and reservation_seconds; active_jobs carries only
 // key, status, input_version, brief_sha256 (:1149-1156). The kind of an active job is read from its models.jobs row; a job without a row, or
 // with an operation the page does not know, is in flight all the same: kind 'unknown' (held, the strictest row).
 const rows=new Map((Array.isArray(m?.jobs)?m.jobs:Object.values(m?.jobs||{})).filter(Boolean).map(j=>[j.key,j]));
 const active=new Set([...rows.values()].filter(j=>REAL_MODEL_ACTIVE.includes(j.status)).map(j=>j.key).concat((m?.active_jobs||[]).map(j=>j.key)));
 for(const key of active){
  const j=rows.get(key);
  if(j&&!REAL_MODEL_ACTIVE.includes(j.status))continue; // the row says it has ended (the active_jobs list was read in the same lock, so this is rare)
  if(j?.operation==='plan-search')continue;
  const known=!!j&&REAL_MODEL_OPERATIONS.includes(j.operation),start=realUnixSeconds(j?.started_at);
  out.push({kind:known?'reading':'unknown',key:'model:'+key,until:start!==null&&Number.isFinite(j.reservation_seconds)?(start+j.reservation_seconds+REAL_HOLD_GRACE_S)*1000:null,estimated:false});
 }
 // query_execution.jobs holds the bootstrap job only (stage1_query_jobs, project_stage1_queries.py:208-223, :478); planned queries are the
 // query_history rows (planned_queries.py:186-209) and stage1_status 'query-action-<status of the pending row>' (project_stage1.py:206).
 const q=s?.query_execution;
 if(q){
  const jobs=Object.values(q.jobs||{}).filter(j=>REAL_BOOTSTRAP_ACTIVE.includes(j.status));
  const pending=(q.query_history?.history||[]).filter(row=>REAL_QUERY_ACTIVE.includes(row?.status));
  const stage=String(s.stage1_status??'');
  if(jobs.length)out.push({kind:'bootstrap',key:'bootstrap:'+jobs.map(j=>j.key).join(','),until:null,estimated:false});
  else if(pending.length||REAL_QUERY_ACTIVE.some(status=>stage==='query-action-'+status))out.push({kind:'query',key:'query',until:null,estimated:false});
 }
 // A background batch reading of this project, from the last progression answer (wiki-stage1-ops.js wsProg); held until the grant expires
 // (run.budget.grant.expires_at, epoch seconds, wiki_project_progression_http.py:614-632), or the fallback when the answer has no grant.
 // A last answer kept through failed reads (prog.unreadable) still counts; once the grant has expired the run cannot go on (:447-450).
 const prog=typeof wsProg==='function'?wsProg():null;
 if(prog&&prog.state==='read'&&prog.value?.status===REAL_BATCH_RUNNING){
  const expires=realUnixSeconds(prog.value.run?.budget?.grant?.expires_at),until=expires!==null?expires*1000+REAL_HOLD_GRACE_S*1000:null;
  if(until===null||until>now)out.push({kind:'batch',key:'batch:'+rt.ref,until,estimated:expires===null});
 }
 return out;
}
const REAL_BATCH_RUNNING='running'; // wiki_project_progression.py:344, :487 (fixtures/batch_reading_status_shapes.json)
// Called after every progression answer (wiki-stage1-ops.js wsProgHold): a running batch puts its hold in the shared list at once (other
// tabs see it too). The hold is dropped only by an answer that settles it (read, not running; or the route is absent); a failed read or one
// another hold kept back never drops it (review-601 P2-1, P3-5). Past the grant expiry the hold simply ends (realLongJobs).
// Another batch of the same project may still run under another key (e.g. an older input version): the answer for this key is then
// stopped or not-started with run.resume_blocked.code stage-progression-attempt-running (wiki_project_progression.py:340, :371-372).
const REAL_BATCH_OTHER='stage-progression-attempt-running';
function realBatchStillRunning(answer){return answer?.status===REAL_BATCH_RUNNING||answer?.run?.resume_blocked?.code===REAL_BATCH_OTHER;}
function realBatchSettled(prog){return !!prog&&(prog.state==='absent'||(prog.state==='read'&&!prog.unreadable&&!realBatchStillRunning(prog.value)));}
function realBatchSync(){
 realHoldsLoad();
 const ref=rt.ref,key='batch:'+ref,now=Date.now(),job=realLongJobs().find(j=>j.kind==='batch');
 if(job){
  const old=realHolds.get(key),until=job.until!==null?Math.max(job.until,now):old&&old.until>now?old.until:now+REAL_HOLD_FALLBACK_S*1000;
  realHolds.set(key,{ref,kind:'batch',until,estimated:job.estimated,origin:'progression',afterRead:false});
 }else if(realHolds.has(key)&&realBatchSettled(typeof wsProg==='function'?wsProg():null)){realHolds.delete(key);realReadDue=true;}
 realHoldsSave();
}
// The batch hold is kept by status reads, not by the local clock (review-601 P1-1). Every tab, after F5, in a new tab, or on another
// project, reads GET /api/projects/<ref>/progression for each live batch hold it finds in the shared list (the gate lets this read through
// while only batch holds are live, real-gate.js realBatchStatusRead), every REAL_BATCH_POLL_MS, backing off after failures (8, 16, 32,
// at most 60 s). Running renews the hold to the grant expiry; any other status (or no route) drops it and reads the overview once; a
// failure keeps it. The current project's own readback (wiki-stage1-ops.js wsProgLoad) does this once the page has read its overview.
const REAL_BATCH_POLL_MS=8000,REAL_BATCH_BACKOFF_MAX_MS=60000;
const realBatchProbes=new Map(); // ref -> {next (ms), failures, inflight}
const realBatchBackoff=failures=>failures?Math.min(REAL_BATCH_POLL_MS*2**(failures-1),REAL_BATCH_BACKOFF_MAX_MS):REAL_BATCH_POLL_MS;
function realBatchUnreadable(){return [...realBatchProbes.values()].some(p=>p.failures>0);}
function realBatchProbe(now=Date.now()){
 // the shared list as this tab knows it (loaded at start, kept in step by the storage event): reading it here is not a write
 for(const [key,hold] of realHolds){
  if(hold.kind!=='batch'||!(hold.until>now)||typeof hold.ref!=='string')continue;
  if(hold.ref===rt.ref&&typeof wsProg==='function'&&wsProg()?.state==='read')continue; // wsProgLoad polls it
  const probe=realBatchProbes.get(hold.ref)||{next:0,failures:0,inflight:false};
  realBatchProbes.set(hold.ref,probe);
  if(probe.inflight||now<probe.next)continue;
  probe.inflight=true;
  realBatchRead(hold.ref,key,probe);
 }
}
async function realBatchRead(ref,key,probe){
 let answer=null;
 try{
  const credential=typeof window==='object'?window?.RESEARCH_PROJECTS?.credential:null;
  if(!credential)throw new Error('no-credential');
  const response=await fetch(projectPath(ref,'progression'),{headers:{Authorization:'Bearer '+credential},cache:'no-store',credentials:'same-origin'});
  const value=await response.json().catch(()=>({}));
  if(response.status===404)answer={status:'absent'};
  else if(response.ok&&typeof value?.status==='string')answer=value;
 }catch(error){
  if(error?.v1Held){probe.inflight=false;probe.next=Date.now()+REAL_BATCH_POLL_MS;return;} // another hold: try later, not a failure
 }
 probe.inflight=false;
 realHoldsLoad();
 const hold=realHolds.get(key);
 if(!answer){probe.failures++;probe.next=Date.now()+realBatchBackoff(probe.failures);if(typeof livePaint==='function')livePaint();return;}
 probe.failures=0;probe.next=Date.now()+REAL_BATCH_POLL_MS;
 if(realBatchStillRunning(answer)){
  const expires=realUnixSeconds(answer.run?.budget?.grant?.expires_at);
  if(hold&&expires!==null)hold.until=expires*1000+REAL_HOLD_GRACE_S*1000;
 }else if(hold){realHolds.delete(key);realBatchProbes.delete(ref);realReadDue=true;}
 realHoldsSave();
 if(typeof livePaint==='function')livePaint();
}
// The page's first read after F5 may already be held: read the status at once instead of waiting for the first tick.
if(typeof queueMicrotask==='function')queueMicrotask(()=>{try{realBatchProbe();}catch(_){}});
const realIsHold=kind=>REAL_LONG_POLICY[kind]?.mode==='hold';
// Hold entries are kept for the whole Host (not per project) and in localStorage (every tab sees them, and they survive F5; real-gate.js).
// After an overview has been read, the overview is the truth for its project: entries of that project that it does not show are dropped
// (a finished job, or a dispatch it now shows), and the hold jobs it shows are added. This is also how a newly opened tab learns of a job
// started elsewhere: its first overview adds it to the shared list.
function realHoldSync(){
 realHoldsLoad();
 const ref=rt.ref,now=Date.now(),jobs=realLongJobs().filter(j=>realIsHold(j.kind)),keys=new Set(jobs.map(j=>j.key));
 // batch holds are settled by status reads only (realBatchSync, realBatchProbe), never by an overview that cannot show a batch
 // nor write-in-flight records (real-gate.js realWriteHoldStart): only the write that made one removes it
 for(const [key,hold] of realHolds)if(hold.ref===ref&&hold.kind!=='batch'&&hold.kind!=='write'&&!keys.has(key))realHolds.delete(key);
 for(const job of jobs){
  if(job.kind==='batch')continue;
  const old=realHolds.get(job.key);
  if(old){if(old.until<=now){old.until=now+REAL_HOLD_RECHECK_S*1000;old.estimated=false;}continue;}
  const until=job.until!==null?Math.max(job.until,now):now+REAL_HOLD_FALLBACK_S*1000;
  realHolds.set(job.key,{ref,kind:job.kind,until,estimated:job.until===null||job.estimated,origin:'overview',afterRead:!realDispatchedHere});
 }
 realHoldsSave();
}
function realHoldInFlight(){return realHoldActive();}
// The sentence shown while a hold is on: seconds left are worked out when it is drawn.
function realLongPauseNote(){
 const now=Date.now(),live=[...realHolds.values()].filter(hold=>hold.kind!=='write'&&hold.until>now); // a write in flight has its own line beside its button
 if(!live.length)return null;
 const until=Math.max(...live.map(hold=>hold.until));
 return {until,seconds:Math.max(0,Math.ceil((until-now)/1000)),estimated:live.some(hold=>hold.estimated),afterRead:live.some(hold=>hold.afterRead),unknown:live.some(hold=>hold.kind==='unknown'),batch:live.every(hold=>hold.kind==='batch'),unreadable:typeof realBatchUnreadable==='function'&&realBatchUnreadable()};
}
// true: do not read /overview on this tick
function realRefreshPaused(){
 const now=Date.now();
 // a project write is out in this or another tab (real-gate.js realWriteHoldStart): a read now would only queue behind it
 if(realHoldActive(now)||realWriteHoldActive(now)){if(realWait){realWait.t0+=now-realWait.last;realWait.last=now;}return true;}
 if(realHolds.size){
  realHoldsLoad(); // another tab may have settled or renewed them
  if(realHoldActive(now)||realWriteHoldActive(now))return true; // another tab's write this tab had not heard of yet holds too
  for(const [key,hold] of realHolds)if(hold.kind!=='write'&&hold.ref!==rt.ref)realHolds.delete(key); // an overview of this project cannot settle another project's entry
  if(realHolds.size){realReadWindowUntil=now+30000;realReadDue=true;return false;} // the limit has passed: one read; realHoldSync re-arms or drops
  realHoldsSave();
 }
 if(realLongLocal){
  if(realLongLocal.ref===rt.ref&&now<realLongLocal.until)return true;
  realLongLocal=null;realReadDue=true;return false;
 }
 const jobs=realLongJobs().filter(j=>!realIsHold(j.kind));
 if(!jobs.length)return false;
 return now-realLastOverviewAt<Math.min(...jobs.map(j=>REAL_LONG_POLICY[j.kind].seconds))*1000;
}
// "every" jobs in flight (the in-flight card says the page reads every N seconds)
function realEverySeconds(){const rows=realLongJobs().filter(j=>!realIsHold(j.kind));return rows.length?Math.min(...rows.map(j=>REAL_LONG_POLICY[j.kind].seconds)):0;}
// ---- The one gate in front of every request that takes the backend's intake lock (project GETs and writes, chat, materials) is
// renderer/src/real-gate.js, the first module of the bundle; test_wiki_v1_read_gate.cjs lists every request site found in the code and
// checks it against the gate.
// ---- Stop and cancel actions stay reachable: they are safety controls. While a hold is on, such an action does not go out at once; the page
// asks first (the same confirm box family: the request itself may interrupt a fetch that runs at the same time) and sends it when the
// researcher confirms. Greyed out writes (realGrayWrites) skip these controls. The list, with where each one lives:
//   models/native/interrupt  "stop the model task"                          real-runtime.js (model-interrupt), livePost
//   models/retire            "close an undispatched record" (cancel-like)   renderer/src/retirement-ui.js, control-intent.js
//   /api/v9/upload/abort     "cancel an upload" (not a project route; it only reads the project under the lock, quickly): never held, no confirm
const REAL_STOP_TAILS=['models/native/interrupt'];
const REAL_STOP_SELECTOR='[data-v7-workflow="model-interrupt"],[data-v7-control="retire"],[data-v95-material-abort]';
let realStopPending=null,realStopAllowed=false;
// true: go ahead now. false: the confirm box was opened and `run` waits for the answer.
function realStopGate(run,kind='stop'){
 if(!realHoldActive()||realStopAllowed)return true;
 realStopPending={run,kind};rt.stopConfirm=kind;livePaint();return false;
}
document.addEventListener('click',async e=>{
 const choice=e.target.closest('[data-ws-stop-confirm]');
 if(!choice)return;
 e.preventDefault();e.stopImmediatePropagation();
 const pending=realStopPending;realStopPending=null;rt.stopConfirm=false;
 if(choice.dataset.wsStopConfirm!=='yes'||!pending){livePaint();return;}
 realStopAllowed=true;realConfirmUntil=Date.now()+120000; // confirmed: the request, and the reads of its own flow, may go out
 try{await pending.run();}finally{realStopAllowed=false;realConfirmUntil=0;}
});
// After a write: no read when it started a long job, and none after a stop during a hold (the look-now button reads, with its own confirm).
function realReadHeldAfter(tail,body,answer){return realLongDispatch(tail,body,answer)||(REAL_STOP_TAILS.includes(tail)&&realHoldActive());}
// A write that has just started a long job. Only an answer that says the job really started counts (realDispatchStarted); the job is noted
// from the answer plus the overview the page already has, because reading now is what must not happen. Hold rows: until the job's limit.
// Every rows: the row's interval.
// The answers are the backend's 2xx bodies (fixtures/long_job_shapes.json, checked by test_long_job_shapes.py). Every one of them is an
// intake receipt: status "saved" once committed (project_intake.py:276) and replayed true for a repeated key (:172), in which case nothing
// was started. The job state is in a field of its own:
//   sources/execute  job_status "queued" (project_stage1_source_service.py:779) and dispatch.submitted true (project_source_dispatcher.py:97,
//                    added by project_stage1_source_http.py:63-77; false when the worker could not be started)
//   models/actions   model_status "queued" (project_model.py:1859-1862) and job = the public job row (:1881-1886), whose status is queued or
//                    already running, or already terminal when the run ended at once
//   query-bootstrap  query_status "bootstrap-queued" (project_stage1_queries.py:511)
//   query-execute    query_status "dispatch-unobserved" (project_stage1_queries.py:1017 <- planned_queries.py:695)
function realDispatchStarted(tail,answer){
 if(!answer||typeof answer!=='object'||answer.status!=='saved'||answer.replayed!==false||realOutcome(answer)==='unsent')return false;
 if(tail==='stage1/sources/execute')return answer.job_status==='queued'&&answer.dispatch?.submitted===true;
 if(tail==='models/actions')return answer.model_status==='queued'&&(!answer.job||REAL_MODEL_ACTIVE.includes(answer.job.status));
 if(tail==='stage1/query-bootstrap')return answer.query_status==='bootstrap-queued';
 if(tail==='stage1/query-execute')return answer.query_status==='dispatch-unobserved';
 return false;
}
function realLongDispatch(tail,body,answer){
 if(!liveReal()||!realDispatchStarted(tail,answer))return false;
 const now=Date.now();let kind,until=null,estimated=false;
 if(tail==='stage1/sources/execute'){const t=realSourceTimeout();kind='source';until=now+(t.seconds+REAL_HOLD_GRACE_S)*1000;estimated=t.estimated;const grant=realUnixSeconds(rt.overview?.stage1?.source_execution?.grants?.[body?.grant_ref]?.expires_at);if(grant!==null&&grant*1000>now)until=Math.min(until,grant*1000);}
 else if(tail==='models/actions'){
  // the answer's own job row names the operation and its limit (started_at + reservation_seconds); the offer is the fallback
  const job=answer.job&&typeof answer.job==='object'?answer.job:null,o=realModelOffers().find(x=>x.offer_ref===(job?.offer_ref??body?.offer_ref));
  const operation=job?.operation??o?.operation;
  if(operation==='plan-search')return false;
  kind=REAL_MODEL_OPERATIONS.includes(operation)?'reading':'unknown';
  const start=realUnixSeconds(job?.started_at);
  if(start!==null&&Number.isFinite(job.reservation_seconds))until=Math.max(now,(start+job.reservation_seconds+REAL_HOLD_GRACE_S)*1000);
  else if(Number.isFinite(o?.max_seconds)&&o.max_seconds>0)until=now+(o.max_seconds+REAL_HOLD_GRACE_S)*1000;
  else{until=now+REAL_HOLD_FALLBACK_S*1000;estimated=true;}
 }
 else if(tail==='stage1/query-bootstrap')kind='bootstrap';
 else kind='query';
 realDispatchedHere=true;
 if(realIsHold(kind)){realHoldsLoad();realHolds.set('local:'+tail+':'+now,{ref:rt.ref,kind,until,estimated,origin:'dispatch',afterRead:false});realHoldsSave();}
 else realLongLocal={ref:rt.ref,kind,until:now+REAL_LONG_POLICY[kind].seconds*1000};
 return true;
}
// The manual "look now" button (and every "read again" button): while a hold is on it asks first, in the page's own confirm (rt.refreshConfirm).
function realRefreshByHand(){
 if(realHoldActive()){rt.refreshConfirm=true;livePaint();return;}
 return liveRefresh(rt.ref,{list:true});
}
document.addEventListener('click',async e=>{
 const choice=e.target.closest('[data-ws-refresh-confirm]');
 if(!choice)return;
 e.preventDefault();e.stopImmediatePropagation();
 const yes=choice.dataset.wsRefreshConfirm==='yes';
 rt.refreshConfirm=false;
 if(!yes){livePaint();return;}
 realConfirmUntil=Date.now()+120000; // the researcher confirmed: the reads that follow (this refresh and the ones it starts) may go out
 const held=realHeldRefresh;realHeldRefresh=null;
 try{
  if(rt.bootHeld&&typeof liveBoot==='function'){rt.bootHeld=false;await liveBoot();} // the page's first read was held: run it now
  else await liveRefresh(...(held&&held.length?held:[rt.ref,{list:true}]));
 }finally{realConfirmUntil=0;}
});
// Write controls are greyed out while a hold is on, with the reason beside them (the same reason wsLock gives the ws buttons).
function realGrayWrites(app){
 if(!realHoldActive()||typeof app?.el?.querySelectorAll!=='function')return;
 for(const button of app.el.querySelectorAll('[data-v1-write]')){
  if(typeof button.matches==='function'&&button.matches(REAL_STOP_SELECTOR))continue; // stop and cancel controls stay usable
  if(typeof button.matches==='function'&&button.matches('[data-live-action="refresh"]'))continue; // look now / refresh: a read that asks first (realRefreshByHand)
  button.disabled=true;
  if(button.dataset)button.dataset.wsHeld='1';
 }
}
// The seconds count down on the page without any request; the seconds a write has been waiting (wsActText, data-ws-act-since) count up.
const realActWaited=since=>String(Math.max(0,Math.floor((Date.now()-Number(since))/1000)));
if(typeof setInterval==='function')setInterval(()=>{try{for(const span of apps[0].el.querySelectorAll('[data-ws-hold-until]'))span.textContent=String(Math.max(0,Math.ceil((Number(span.dataset.wsHoldUntil)-Date.now())/1000)));}catch(_){}try{for(const span of apps[0].el.querySelectorAll('[data-ws-act-since]'))span.textContent=realActWaited(span.dataset.wsActSince);}catch(_){}},1000);
// ---- Waiting for the result of a write. A write that the service only dispatched or queued (realOutcome) is read again, on the
// timer, until the overview shows an end or REAL_WAIT_LIMIT_MS has passed; the page says it is waiting, then says it gave up.
// "End" = nothing is in flight any more and the overview either was seen busy meanwhile or differs from the one read before the write
// (the service had not landed it when the first read ran: that read shows the old state, which is not an end). Reads only; the write is
// never repeated. A dispatch-unobserved action with no write behind it (page opened later) is read for the same limit.
const REAL_WAIT_LIMIT_MS=5*60*1000;
let realWait=null,realDispatchSince=null;
function realSig(){
 const p=rt.overview?.project,s=rt.overview?.stage1;
 if(!p)return '';
 const states=value=>Object.values(value?.jobs||{}).map(j=>j&&j.status);
 return JSON.stringify([p.revision,s?.ledger?.state_sha256??null,s?.stage1_status??null,s?.query_execution?.status??null,states(s?.query_execution),states(s?.source_execution),(s?.query_execution?.query_history?.history||[]).length,(rt.overview?.models?.active_jobs||[]).length,states(rt.overview?.models),s?.progress?.next_action?.reason??null]);
}
function realWaitingRows(){return typeof wsInflightRows==='function'?wsInflightRows().filter(row=>row.kind==='active'||row.status==='dispatch-unobserved'):[];}
function realWaitStart(act,before){
 realWait={act,ref:rt.ref,before,t0:Date.now(),last:Date.now(),seenBusy:false};
 act.waiting=true;act.waitTimedOut=false;act.reads=1;
 realWaitCheck();
}
// true: still waiting (the timer reads again)
function realWaitCheck(){
 const w=realWait;
 if(!w)return false;
 const end=fields=>{Object.assign(w.act,fields,{waiting:false});realWait=null;livePaint();return false;};
 if(w.ref!==rt.ref||rt.act!==w.act)return end({});
 const now=Date.now();
 if(realHoldActive(now))w.t0+=now-w.last; // the time a hold keeps the page from reading is not waiting time
 w.last=now;
 const busy=realWaitingRows().length>0;
 if(busy)w.seenBusy=true;
 if(!busy&&(w.seenBusy||realSig()!==w.before))return end({});
 if(Date.now()-w.t0>REAL_WAIT_LIMIT_MS)return end({waitTimedOut:true,waitMinutes:Math.max(1,Math.round((now-w.t0)/60000))});
 return true;
}
function realWaitAfterRefresh(){if(realWait){realWait.act.reads=(realWait.act.reads||1)+1;realWaitCheck();}}
// What the timer asks: should it read again for a reason of this file?
function realAutoRefreshWanted(){
 if(realReadDue){realReadDue=false;return true;} // the pause after a long-job dispatch is over: one read
 if(realHeldRefresh&&!realGateBlocked())return true; // a refresh the hold kept back: it runs now (liveRefresh takes its arguments)
 if(realWaitCheck())return true;
 if(realWaitingRows().some(row=>row.status==='dispatch-unobserved')){
  if(realDispatchSince===null)realDispatchSince=Date.now();
  return Date.now()-realDispatchSince<=REAL_WAIT_LIMIT_MS;
 }
 realDispatchSince=null;
 return realLongJobs().length>0; // bootstrap / query in flight (the policy table sets how often); a hold row is kept back by realRefreshPaused
}
// Every POST passes here once: whether one was sent and how it ended is read from realLastPost, never guessed.
const realOldRequest=liveRequest;
liveRequest=async function(path,body,...rest){
 realReqSeq++;
 if(!body){const value=await realOldRequest(path,body,...rest);if(/\/overview$/.test(String(path)))realLastOverviewAt=Date.now();return value;}
 realPostSeq++;
 // while it is out, the polls of every tab wait (real-gate.js realWriteHoldStart); its record goes before the caller's follow-up read
 const writeHold=realWriteHoldFor(path);
 try{const value=await realOldRequest(path,body,...rest);realLastPost={ok:true,path,value};return value;}
 catch(error){realLastPost={ok:false,path,code:error?.message,status:error?.status,kind:error?.v1Refused?'not-sent':error?.status>=400&&error?.status<500?'refused':'submit'};throw error;}
 finally{if(writeHold)realWriteHoldEnd(writeHold);}
};
// A project write (not stop or cancel: those are quick and must stay reachable) gets a write-in-flight record; the key comes back.
function realWriteHoldFor(path){
 const url=String(path);
 if(!liveReal()||!/^\/api\/projects(?:[\/?]|$)/.test(url)||REAL_STOP_ROUTE.test(url))return null;
 const m=url.match(/^\/api\/projects\/([^\/?]+)(?:\/([^?]*))?/);
 let ref=null;try{ref=m?decodeURIComponent(m[1]):null;}catch(_){}
 return realWriteHoldStart(ref,m?m[2]||'':'create');
}
// The researcher's own words, written on the page. Without them no authorization is sent.
function realResearcherWords(action){const words=typeof wsgActionWords==='function'?wsgActionWords(action):'';if(!words){rt.error=apps[0]?.lang==='zh'?'请先在这张授权卡里写下授权理由，并勾选确认。':rl('请先在这张授权卡里写下授权理由，并勾选确认。','Authorizing needs a reason box that only the Simplified Chinese page has. Switch the language to Simplified Chinese to authorize.','授權需要填寫理由，理由框只在簡體中文頁面。請切換到簡體中文再授權。');livePaint();realActNotSent(realActHintPeek(),'','reason-required');realFocusReason(action);}return words;}
// The reason box lives in a card that may be folded: open the fold and put the cursor in the box, instead of only reporting the error.
function realFocusReason(action){
 const box=document.querySelector(`[data-wsg-reason-words="${action}"]`);if(!box)return;
 for(let node=box.parentElement;node;node=node.parentElement)if(node.tagName==='DETAILS'&&!node.open)node.open=true;
 if(typeof box.scrollIntoView==='function')box.scrollIntoView({block:'center'});if(typeof box.focus==='function')box.focus();
}
// livePost returns early (no error) while the page is busy; the request was then never sent, so keep the words.
function realCanSend(){return !(rt.busy||rt.loading||rt.pending||rt.controlHeld);}
function realReasonDone(action,wasSent){if(wasSent&&!rt.error&&typeof wsgClearReason==='function'){wsgClearReason(action);livePaint();}}
// Every write below is offered by the current production service. Reads never dispatch work.
function realActionEnvelope(view){const p=rt.overview?.project;return !!(p&&p.project_ref===rt.ref&&view?.project_ref===rt.ref&&view.revision===p.revision);}
function realModelOffers(){const value=rt.overview?.model_offers;return realActionEnvelope(value)&&Array.isArray(value.offers)?value.offers:[];}
function realReadingOffer(detail=rt.paperDetail){
 const p=rt.overview?.project,b=detail?.binding,o=detail?.reading_offer;
 if(!realCurrent(detail)||b?.project_ref!==rt.ref||b.input_version!==p.input_version||b.brief_sha256!==p.brief_sha256||b.ledger_state_sha256!==rt.overview?.stage1?.ledger?.state_sha256)return null;
 return o?.kind==='Stage1SavedReadingOfferPreview'&&o.operation==='read-paper'&&o.project_ref===rt.ref&&o.work_ref===detail.row?.work_id&&o.available===true&&typeof o.snapshot_sha256==='string'&&/^[a-f0-9]{64}$/.test(o.snapshot_sha256)?o:null;
}
function realReadingExecutable(o){const p=rt.overview?.project;return !!(p&&o?.available===true&&o.operation==='read-paper'&&o.input_version===p.input_version&&o.brief_sha256===p.brief_sha256&&typeof o.work_ref==='string'&&o.work_ref&&/^[a-f0-9]{64}$/.test(o.snapshot_sha256||'')&&/^[a-f0-9]{64}$/.test(o.offer_sha256||'')&&o.offer_ref==='model-offer-'+o.offer_sha256.slice(0,32)&&typeof o.expires_at==='string'&&Date.parse(o.expires_at)>Date.now());}
function realBasis(){return JSON.stringify([rt.ref,rt.overview?.project?.revision,rt.overview?.project?.input_version,rt.overview?.project?.brief_sha256,rt.overview?.stage1?.ledger?.state_sha256]);}
function realFollowupTargets(){const p=rt.overview?.project;return (rt.modelHistory?.actions||[]).map(row=>row.result||row).filter(j=>p&&j.project_ref===rt.ref&&j.input_version===p.input_version&&j.brief_sha256===p.brief_sha256&&j.operation!=='follow-up'&&['completed','content-review-pending','plan-validated-not-executed'].includes(j.status)&&j.output_ref&&j.output_sha256);}
function realFollowupDraft(){const p=rt.overview?.project,d=rt.followupDraft;return d&&d.ref===rt.ref&&d.input_version===p?.input_version?d:{ref:rt.ref,input_version:p?.input_version,output_ref:'',output_sha256:'',question:''};}
function realFollowupEnabled(){const p=rt.overview?.project,m=rt.overview?.models;return !!(p&&m?.project_ref===rt.ref&&m.input_version===p.input_version&&m.brief_sha256===p.brief_sha256&&m.followup_available===true&&m.followup_stages?.includes(1));}
function realFollowupOffers(){const p=rt.overview?.project;return realFollowupEnabled()?realModelOffers().map((o,i)=>({o,i})).filter(({o})=>p&&o.operation==='follow-up'&&o.stage===1&&o.available===true&&o.input_version===p.input_version&&o.brief_sha256===p.brief_sha256):[];}
function realFollowup(app){
 if(app.stage!==1)return '';const p=rt.overview?.project,m=rt.overview?.models,d=realFollowupDraft(),targets=realFollowupTargets(),offers=realFollowupOffers(),connected=realFollowupEnabled(),remaining=Number.isFinite(p?.settings?.budgets?.model_calls)&&Number.isFinite(m?.calls_reserved)?Math.max(0,p.settings.budgets.model_calls-m.calls_reserved):null;
 const target=targets.find(j=>j.output_ref===d.output_ref&&j.output_sha256===d.output_sha256),disabled=!connected||remaining===null||remaining<1||!target?'disabled':liveDisabled();
 return `<section class="real-workflow" data-v7-followup><h3>${rl('针对保存输出继续提问','Ask about a saved output')}</h3><p>${connected?rl('每次明确授权后建立一条受控内容任务，使用服务器绑定的有限历史。','Each explicit authorization creates a controlled content task using the limited history bound by the server.'):rl('当前服务尚未提供补充问答接口；保存输出仍可在下方查看。','This service has not offered follow-up Q&A. Saved outputs remain available below.')}</p><p>${rl('当前项目可用模型调用','Remaining project model calls')}: ${rx(remaining)} · ${rl('预算来自当前项目，不自动追加','Limits come from the current project and are not increased automatically')}</p>
 <label>${rl('提问针对的保存输出','Saved output to discuss')}<select data-v7-followup-target ${!connected?'disabled':liveDisabled()}><option value="">${rl('请选择输出','Choose an output')}</option>${targets.map(j=>`<option value="${rx(j.output_ref)}" ${d.output_ref===j.output_ref?'selected':''}>${rx(j.operation)} · ${rx(j.work_ref||j.output_ref.slice(0,12))} · ${rx(j.status)}</option>`).join('')}</select></label>
 <label>${rl('补充问题','Follow-up question')}<textarea data-v7-followup-question rows="3" maxlength="4096" ${!connected?'disabled':liveDisabled()}>${rx(d.question)}</textarea></label><label class="real-confirm"><input data-v7-followup-consent type="checkbox" ${disabled}> ${rl('授权当前项目对选定保存输出执行一次内容问答；不启动新检索、不修改产物或审阅决定。','Authorize one content discussion about this saved output in the current project; no new search or artifact/review changes.')}</label><button type="button" class="hs-button" data-v7-workflow="followup-authorize" ${disabled}>${rl('保存提问并授权一次','Save question & authorize once')}</button>
 ${offers.map(({o,i})=>`<div class="live-callout"><strong>${rl('服务器已授权的提问','Server-authorized question')}</strong><p>${rx(o.question)}</p><small>${rl('针对输出','Target output')}: ${rx(o.output_ref)}</small>${realButton('followup-send','发送这条已授权提问','Send this authorized question',true,i)}</div>`).join('')}
 <p><small>${rl('回复与原始问题分别保存。任务结束后没有待答问题是正常状态，不表示 Codex 断开。','Questions and replies are saved separately. No pending question after task completion is normal and does not mean Codex disconnected.')}</small></p></section>`;
}
function realCurrent(view){const p=rt.overview?.project;return !!(view&&p&&view.project_ref===rt.ref&&view.input_version===p.input_version&&(!view.revision||view.revision===p.revision)&&(!view.brief_sha256||view.brief_sha256===p.brief_sha256)&&(!view.ledger_state_sha256||view.ledger_state_sha256===rt.overview.stage1?.ledger?.state_sha256));}
function realButton(action,zh,en,enabled=true,index=null,tw=zh){return `<button type="button" class="hs-button" data-v7-workflow="${action}" ${index===null?'':`data-v7-index="${index}"`} ${enabled?liveDisabled():'disabled'}>${rl(zh,en,tw)}</button>`;}
function realLedgerBody(){return {...liveBound(),ledger_state_sha256:rt.overview?.stage1?.ledger?.state_sha256,confirmed:true};}
function realNativeInterruptTargets(){
 const p=rt.overview?.project,m=rt.overview?.models,n=rt.native,v=n?.native_view,hex=x=>typeof x==='string'&&/^[a-f0-9]{64}$/.test(x);
 if(!p||p.project_ref!==rt.ref||!Number.isSafeInteger(p.revision)||p.revision<0||!Number.isSafeInteger(p.input_version)||p.input_version<1||!hex(p.brief_sha256)||!realActionEnvelope(m)||m.input_version!==p.input_version||m.brief_sha256!==p.brief_sha256||m.connected!==true||n?.project_ref!==rt.ref||n.connected!==true||n.automatic_resend!==false||v?.project_ref!==rt.ref||v.failure||!Number.isSafeInteger(v.revision)||v.revision<0||!hex(v.index_sha256)||!hex(v.input_version)||!Array.isArray(v.operations)||!Array.isArray(n.native_actions)||!Array.isArray(m.jobs)||!Array.isArray(m.active_jobs))return [];
 const running=m.active_jobs.filter(j=>j?.status==='running'),jobs=m.jobs.filter(j=>j?.status==='running');
 if(running.length!==1||jobs.length!==1||running[0].key!==n.operation_key||jobs[0].key!==n.operation_key)return [];
 const job=jobs[0];if(job.project_ref!==rt.ref||job.input_version!==p.input_version||job.brief_sha256!==p.brief_sha256)return [];
 return v.operations.filter(o=>typeof o?.action_ref==='string'&&/^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$/.test(o.action_ref)&&hex(o.action_sha256)&&o.can_interrupt===true&&v.operations.filter(other=>other?.action_ref===o.action_ref).length===1&&!n.native_actions.some(a=>a?.operation==='interrupt'&&a.target_ref===o.action_ref&&(a.native_index_sha256==null||a.native_index_sha256===v.index_sha256)&&(a.native_input_version==null||a.native_input_version===v.input_version)&&!(a.status==='known-unsent'&&a.provider_invoked===false))).map(operation=>({operation,view:v,job}));
}
function realNativeControl(app){
 if(app.stage!==1)return '';const p=rt.overview?.project,n=rt.native,targets=realNativeInterruptTargets();
 const observations=p&&n&&p.project_ref===rt.ref&&n.project_ref===rt.ref&&Array.isArray(n.native_actions)?n.native_actions.filter(a=>a?.kind==='ProjectNativeActionObservation.v1'&&a.operation==='interrupt'&&a.project_ref===rt.ref&&a.project_input_version===p.input_version&&a.project_brief_sha256===p.brief_sha256):[];
 if(!targets.length&&!observations.length)return '';
 return `<details class="real-workflow" data-v7-panel="native-control"><summary>${rl('当前原生任务 · 停止请求与记录','Current native task · stop requests & records','當前原生任務 · 停止請求與記錄')}</summary><p>${rl('只向当前任务发出停止请求；回执不代表任务已经停止。结果与已预留额度继续保留，不会自动重发。','Request that the current task stop. A receipt does not mean it has stopped. Results and reserved usage are retained; requests are never resent automatically.','只向當前任務發出停止請求；回執不代表任務已經停止。結果與已預留額度繼續保留，不會自動重發。')}</p>${targets.map((t,i)=>`<p>${rx(t.job.operation)} · ${rx(t.operation.action_ref)}</p><label><input type="checkbox" data-v7-interrupt-confirm="${i}" ${liveDisabled()}>${rl('确认向此任务发出一次停止请求','Confirm one stop request for this task','確認向此任務發出一次停止請求')}</label>${realButton('model-interrupt','请求停止当前任务','Request current task stop',true,i,'請求停止當前任務').replace('<button ','<button data-v7-interrupt-binding="'+rx(realNativeTargetBinding(t))+'" ')}`).join('')}${observations.map(a=>`<p>${rl('停止请求记录','Stop request record','停止請求記錄')}: ${rx(a.status)} · ${rx(a.target_ref)}</p>`).join('')}</details>`;
}
function realNativeTargetBinding(t){return JSON.stringify([rt.ref,rt.overview.project.revision,rt.overview.project.input_version,rt.overview.project.brief_sha256,t.job.key,t.view.revision,t.view.index_sha256,t.view.input_version,t.operation.action_ref,t.operation.action_sha256]);}
function realSourceRecoveryOffer(){
 const p=rt.overview?.project,s=rt.overview?.stage1?.source_execution,o=s?.recovery_offer;
 if(!realActionEnvelope(s)||!o||o.kind!=='Stage1SourceOwnerRecoveryOffer'||o.schema_version!=='1.0.0'||o.operation!=='recover-source-owner'||o.status!=='available'||o.project_ref!==rt.ref||o.revision!==p.revision||o.input_version!==p.input_version||o.brief_sha256!==p.brief_sha256||o.execution_authorized!==false||o.automatic_dispatch!==false||o.automatic_retry!==false||!/^[a-f0-9]{64}$/.test(o.offer_sha256)||o.offer_ref!=='source-owner-recovery-'+o.offer_sha256.slice(0,32))return null;
 return o;
}
function realSavedActions(){
 const p=rt.overview?.project,s=rt.overview?.stage1;if(!p||!s)return '';
 const source=s.source_execution||{},grants=Object.values(source.grants||{}),jobs=Object.values(source.jobs||{}),offers=realModelOffers();
 const allowed=(realActionEnvelope(source)?grants:[]).filter(g=>g.status==='authorized'&&g.input_version===p.input_version&&g.brief_sha256===p.brief_sha256&&g.expires_at*1000>Date.now()&&!jobs.some(j=>j.grant_ref===g.grant_ref));
 const reading=offers.filter(realReadingExecutable);
 const registration=s.reading_registration,ready=!!(s.ledger&&s.checkpoint?.current===true&&s.saved_records_connected===true&&registration?.status==='ready'&&registration.grants_execution===false&&registration.missing_works?.length===0&&realCurrent(registration));
 return `<details class="real-workflow" data-v7-panel="sources"><summary>${rl('来源、阅读与交付','Sources, reading & delivery')}</summary><p>${rl('先从下方候选列表选择论文，分别完成筛选、来源、阅读与审阅。保存交付不代表覆盖门槛已通过。','Choose a paper below to screen, acquire, read and review it. A saved delivery does not mean the coverage gate passed.')}</p>
 ${realSourceRecoveryOffer()?`<p>${rl('服务重启后可恢复来源控制权与历史；原任务仍可能结果未知，此操作不会重发，也不授权新的来源或模型调用。','After a service restart, restore source control and history. Previous tasks can remain unknown; this action neither retries them nor authorizes a source or model call.','服務重啟後可恢復來源控制權與歷史；原任務仍可能結果未知，此操作不會重發，也不授權新的來源或模型呼叫。')}</p>${realButton('source-recover-owner','恢复来源控制权','Restore source control',true,null,'恢復來源控制權')}`:''}
 ${realActionEnvelope(source)&&jobs.some(j=>j.owner_recovery)?`<p role="status">${rl('已记录来源控制权恢复；原任务仍结果未知，未重新执行。','Source control recovery is recorded; the previous task remains unknown and was not executed again.','已記錄來源控制權恢復；原任務仍結果未知，未重新執行。')}</p>`:''}
 ${jobs.map(j=>`<p>${rx(j.work_ref)} · ${rl('来源','Acquisition')}: ${rx(j.status)} · ${rl('解析','Parsing')}: ${rx(j.followup?.status)} ${rx(j.failure?.code||j.followup?.failure?.code||'')}</p>`).join('')}
 ${allowed.map(g=>`<p>${rx(g.work_ref)} ${realButton('source-execute','执行已授权来源获取','Execute authorized acquisition',true,grants.indexOf(g))}</p>`).join('')}
 ${reading.map(o=>`<p>${rx(o.work_ref)} ${realButton('reading-execute','运行已授权 Codex 阅读','Run authorized Codex reading',true,offers.indexOf(o))}</p>`).join('')}
 <div class="real-action-row">${realButton('checkpoint','检查当前覆盖与状态','Checkpoint coverage & state',!!s.ledger)}${realButton('prepare','准备已审阅文献交付','Prepare reviewed delivery',ready)}</div>
 <p>${rl('当前阅读登记','Reading registration')}: ${rx(registration?.status)} · ${rl('缺少文献登记','Missing readings')}: ${rx(registration?.missing_works?.length)}</p>${realCoverage()}</details>`;
}
function realPaperActions(){
 const d=rt.paperDetail;if(!realCurrent(d)||d.binding?.ledger_state_sha256!==rt.overview?.stage1?.ledger?.state_sha256)return '';
 const row=d.row,reading=d.reading_offer,source=rt.sourceOffer,work=row.work_id;
 return `<section class="hs-panel live-files real-workflow" data-v7-paper-review><h3>${rx(row.metadata?.title||work)}</h3><p>${rl('筛选决定只更新当前论文；来源与阅读仍需单独执行。','Screening changes only this paper; acquisition and reading are separate steps.')}</p><label>${rl('筛选决定','Screening decision')}<select data-v7-screen><option value="pending">${rl('待定','Pending')}</option><option value="include">${rl('纳入','Include')}</option><option value="exclude">${rl('排除','Exclude')}</option></select></label><label>${rl('决定理由','Rationale')}<textarea data-v7-screen-note rows="2" maxlength="4096"></textarea></label>${realButton('screen','保存筛选决定','Save screening decision')}
 <div class="real-action-row">${realButton('source-preview','查看公开来源获取条件','Inspect source acquisition')}${realButton('reading-authorize','授权一次 Codex 阅读','Authorize one Codex reading',!!realReadingOffer(d))}${realButton('source-review','审阅已保存来源笔记','Review saved-source notes')}</div>
 <p>${rl('阅读条件','Reading eligibility')}: ${rx(reading?.available?rl('已有可读来源','Saved source available'):reading?.blocked_reason)}</p>
 ${source&&source.work_ref===work?`<div class="live-callout"><p>${rl('来源获取条件','Source acquisition offer')}: ${rx(source.status||source.blocked_reason||source.refusal||source.runner_connected)}</p><details><summary>${rl('来源与许可范围','Source & permission scope')}</summary><pre class="live-record">${rx(JSON.stringify(source,null,2))}</pre></details>${realButton('source-authorize','授权此公开来源获取','Authorize this source acquisition',source.runner_connected===true&&!!source.offer_ref&&!!source.offer_sha256)}</div>`:''}
 <label>${rl('本次阅读授权说明','Authorization explanation for this reading')}<textarea data-v7-reading-consent rows="2" maxlength="4096" placeholder="${rl('确认本次只读取这份已保存来源；此说明保存到授权记录。','Authorize reading only this saved source; this explanation is saved with the permission.')}"></textarea></label><p><small>${realFollowupEnabled()?rl('此说明不改变 Harness 的阅读提示词。阅读输出保存后，可在 Codex 区域选择该输出进行补充内容问答。','This explanation does not change the Harness reading prompt. After the output is saved, select it in the Codex panel for follow-up questions.','此說明不改變 Harness 的閱讀提示詞。閱讀輸出保存後，可在 Codex 區域選擇該輸出進行補充內容問答。'):rl('此说明不改变 Harness 的阅读提示词。保存后可查看阅读输出；当前服务的补充内容问答未接通。','This explanation does not change the Harness reading prompt. Saved reading output remains available to inspect; follow-up Q&A is unconnected in this service.','此說明不改變 Harness 的閱讀提示詞。保存後可查看閱讀輸出；目前服務的補充內容問答未接通。')}</small></p>
 </section>`;
}
const realNoteFields={classification:['topic_cluster','method','geography','population','data_type','domain'],findings:['question','data','method','main_findings','limitations','relevance','transferability']};
const realFieldNames={topic_cluster:['主题','Topic'],method:['方法','Method'],geography:['地区','Geography'],population:['研究对象','Population'],data_type:['数据类型','Data type'],domain:['领域','Domain'],question:['研究问题','Question'],data:['数据','Data'],main_findings:['主要发现','Findings'],limitations:['局限','Limitations'],relevance:['相关性','Relevance'],transferability:['可迁移性','Transferability']};
function realReadingReview(){
 const v=rt.readingView;if(!realCurrent(v))return '';const source=v.source_mode==='saved-source-review',notes=source?v:v.draft,offer=v.reading_review_offer;if(!notes)return '';
 return `<section class="hs-panel live-files real-workflow" data-v7-reading-review><h3>${rl('阅读与证据审阅','Reading & evidence review','閱讀與證據審閱')}</h3><p>${rl('原始输出保留不变；只保存你确认的注释。无法核实的字段保留 Unknown。','The original output is retained. Save only reviewed annotations; unverifiable fields stay Unknown.','原始輸出保持不變；只儲存你確認的註解。無法核實的欄位保留 Unknown。')}</p><details><summary>${rl('查看来源与原文','Inspect sources & original output','查看來源與原文')}</summary><pre class="live-record">${rx(JSON.stringify(source?{sources:v.sources,claims:v.claims}:v.draft,null,2))}</pre></details>
 <details><summary>${rl('编辑阅读笔记','Edit reading notes','編輯閱讀筆記')}</summary><div class="real-note-grid">${Object.entries(realNoteFields).flatMap(([group,fields])=>fields.map(k=>`<label>${rl(...realFieldNames[k])}<textarea rows="2" maxlength="4096" data-v7-note="${group}.${k}">${rx(notes[group]?.[k])}</textarea></label>`)).join('')}</div><label class="real-confirm"><input type="checkbox" data-v7-reading-confirm> ${rl('我已审阅这些注释；保存不代表 Stage1 完成。','I reviewed these notes; saving is not Stage1 completion.','我已審閱這些註解；儲存不代表 Stage1 完成。')}</label>${realButton('reading-save','保存审阅笔记','Save reviewed notes',!!offer?.offer_ref)}</details>
 ${(v.offers||[]).map((o,i)=>`<details class="real-claim"><summary>${rl('审阅证据片段','Review evidence span','審閱證據片段')} ${o.evidence_index+1}</summary><blockquote>${rx(o.quote)}</blockquote><p><small>${rx(o.source_id)}</small></p><label>${rl('此片段支持或反对的主张','Claim supported or challenged','此片段支持或反對的主張')}<textarea data-v7-claim-text="${i}" rows="2" maxlength="4096"></textarea></label><label>${rl('关系','Relation','關係')}<select data-v7-claim-relation="${i}">${['pending','supports','partial','contradicts','unclear','unverifiable','context'].map(x=>`<option value="${x}">${x}</option>`).join('')}</select></label><label>${rl('证据范围','Evidence level','證據範圍')}<select data-v7-claim-level="${i}"><option value="abstract">${rl('摘要','Abstract','摘要')}</option><option value="full-text">${rl('全文','Full text','全文')}</option></select></label><label>${rl('章节位置','Section','章節位置')}<input data-v7-claim-section="${i}" maxlength="4096"></label>${realButton('claim-save','保存这条证据审阅','Save this evidence review',true,i)}</details>`).join('')}</section>`;
}
function realCoverage(){
 const s=rt.overview?.stage1,a=s?.coverage_actions;if(!a||a.ledger_state_sha256!==s.ledger?.state_sha256)return '';
 const offers=a.offers||[],o=offers[rt.coverageIndex],d=o?.document||{},claimSelect=(attr,key,label)=>`<label>${rx(label)}<select ${attr}="${rx(key)}"><option value="">Unknown</option>${(d.claims||[]).map(c=>`<option value="${rx(c.claim_ref)}">${rx(c.text)}</option>`).join('')}</select></label>`;
 let fields='';
 if(o?.operation==='review-work')fields=`<h4>${rx(d.title)}</h4><p>${rl('为相关主题和身份信息选择已有证据；无证据时保持 Unknown。','Choose saved evidence for topics and identity; missing evidence stays Unknown.','為相關主題和身分資訊選擇已有證據；無證據時保持 Unknown。')}</p>${(d.clusters||[]).map(c=>claimSelect('data-v7-cluster',c.cluster_id,c.title||c.cluster_id)).join('')}<label>${rl('身份核实','Identity assessment','身分核實')}<select data-v7-identity><option value="unverifiable">${rl('无法核实','Unverifiable','無法核實')}</option><option value="verified">${rl('已核实','Verified','已核實')}</option><option value="conflict">${rl('存在冲突','Conflict','存在衝突')}</option></select></label>${['title','authors','year','identifier','version'].map(k=>claimSelect('data-v7-identity-claim',k,k)).join('')}<label class="real-confirm"><input type="checkbox" data-v7-closest> ${rl('已核实为最接近研究','Verified closest work','已核實為最接近研究')}</label><label>${rl('审阅理由','Rationale','審閱理由')}<textarea data-v7-coverage-note rows="2" maxlength="4096"></textarea></label><details><summary>${rl('证据原文','Saved evidence','證據原文')}</summary><pre class="live-record">${rx(JSON.stringify(d.claims,null,2))}</pre></details>`;
 else if(o?.operation==='receipt')fields=`<p>${rx(d.query)} · ${rx(d.result_count)}</p><label>${rl('查询结果是否截断','Were results truncated?','查詢結果是否被截斷')}<select data-v7-truncated><option value="">Unknown</option><option value="true">${rl('是','Yes','是')}</option><option value="false">${rl('否','No','否')}</option></select></label><label>${rl('观察说明','Observation','觀察說明')}<textarea data-v7-coverage-note rows="2" maxlength="4096"></textarea></label>${typeof wsReceiptLimits==='function'?wsReceiptLimits(d):''}`;
 else if(o?.operation==='human-action')fields=`<label>${rl('覆盖决定','Coverage decision','覆蓋決定')}<select data-v7-coverage-decision><option value="">${rl('请选择','Choose','請選擇')}</option><option value="accept-stop">${rl('请求停止，仍受证据门槛约束','Request stop, subject to evidence gate','請求停止，仍受證據門檻約束')}</option><option value="request-cluster">${rl('补充某个主题','Request a cluster','補充某個主題')}</option></select></label><label>${rl('待补充主题','Cluster for requested coverage','待補充主題')}<select data-v7-coverage-cluster><option value="">${rl('请选择','Choose','請選擇')}</option>${(d.clusters||[]).map(c=>`<option value="${rx(c.cluster_id)}">${rx(c.title||c.cluster_id)}</option>`).join('')}</select></label><label>${rl('说明','Instruction','說明')}<textarea data-v7-coverage-note rows="2" maxlength="4096"></textarea></label>`;
 else if(o)fields=`<p>${rl('目标覆盖轮次','Target coverage round','目標覆蓋輪次')}: ${rx(d.round_number)} · ${rl('轮次变更不会自动执行检索','Changing the round does not run a search','輪次變更不會自動執行檢索')}</p>`;
 const names={'review-work':rl('审阅论文覆盖','Review paper coverage','審閱論文覆蓋'),receipt:rl('记录查询限制','Record query limits','記錄查詢限制'),'open-round':rl('开启下一轮','Open next round','開啟下一輪'),'close-round':rl('关闭当前轮','Close current round','關閉目前輪'),'human-action':rl('人工覆盖决定','Human coverage decision','人工覆蓋決定')};
 return `<details class="real-workflow"><summary>${rl('覆盖与停止条件','Coverage & stopping conditions','覆蓋與停止條件')}</summary><p>${(a.blockers||[]).map(x=>rx(typeof x==='string'?x:x.code)).join(' · ')||rl('暂无阻塞记录','No blockers recorded','暫無阻塞紀錄')}</p><label>${rl('当前可审阅操作','Available review action','目前可審閱操作')}<select data-v7-coverage-choice><option value="">${rl('请选择','Choose','請選擇')}</option>${offers.map((x,i)=>`<option value="${i}" ${i===rt.coverageIndex?'selected':''}>${rx(names[x.operation]||x.operation)} · ${rx(x.document?.title||x.document?.query||'')}${typeof wsReceiptStatusNote==='function'?wsReceiptStatusNote(x):''}</option>`).join('')}</select></label>${o?`<div data-v7-coverage-form>${fields}${realButton('coverage-save','保存覆盖审阅','Save coverage review',!a.held,null,'儲存覆蓋審閱')}</div>`:''}</details>`;
}
function realText(value){if(typeof value!=='string'||!value.trim()||new TextEncoder().encode(value).length>4096||/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/u.test(value))throw new Error(rl('请填写完整文字，每项不超过4096字节','Enter valid text within 4096 UTF-8 bytes','請填寫完整文字，每項不超過 4096 位元組'));return value;}
function realSourceOffer(value,ref,work){
 const p=rt.overview?.project,d=value?.document,b=d?.binding,detail=rt.paperDetail,ledger=rt.overview?.stage1?.ledger?.state_sha256;
 if(!p||p.project_ref!==ref||d?.kind!=='Stage1ProjectSourceAuthorizationOffer'||d.project_ref!==ref)throw new Error('read-project-binding-mismatch');
 if(!realCurrent(detail)||!work||detail.row?.work_id!==work||detail.binding?.ledger_state_sha256!==ledger||value.work_ref!==work||d.selected?.work_id!==work)throw new Error('read-source-work-binding-mismatch');
 if(value.revision!==p.revision||b?.input_version!==p.input_version||b.brief_sha256!==p.brief_sha256||!ledger||b.ledger_state_sha256!==ledger)throw new Error('read-source-input-binding-mismatch');
 // The server validates the complete canonical document again on authorization.
 if(typeof value.offer_sha256!=='string'||! /^[a-f0-9]{64}$/.test(value.offer_sha256)||value.offer_ref!=='project-source-'+value.offer_sha256.slice(0,32))throw new Error('read-source-offer-binding-mismatch');
 return {...value,project_ref:ref,input_version:b.input_version,brief_sha256:b.brief_sha256,ledger_state_sha256:b.ledger_state_sha256};
}
async function realRead(tail,property){
 const ref=rt.ref,basis=realBasis(),epoch=rt.epoch,work=property==='sourceOffer'?rt.paperDetail?.row?.work_id:null;
 let value=await liveRequest(projectPath(ref,tail));
 if(ref!==rt.ref||basis!==realBasis()||epoch!==rt.epoch)return false;
 if(property==='sourceOffer'){
  if(!work||tail!=='stage1/sources/works/'+encodeURIComponent(work))throw new Error('read-source-work-binding-mismatch');
  value=realSourceOffer(value,ref,work);
 }
 if(value.project_ref!==ref)throw new Error('read-project-binding-mismatch');
 rt[property]=value;livePaint();return true;
}
document.addEventListener('change',e=>{
 if(e.target.matches('[data-v7-followup-target]')){const target=realFollowupTargets().find(j=>j.output_ref===e.target.value);rt.followupDraft={...realFollowupDraft(),output_ref:target?.output_ref||'',output_sha256:target?.output_sha256||''};livePaint();}
 if(e.target.matches('[data-v7-coverage-choice]')){rt.coverageIndex=e.target.value===''?null:Number(e.target.value);livePaint();document.querySelector('[data-v7-coverage-form]')?.closest('details')?.setAttribute('open','');}
});
document.addEventListener('input',e=>{if(e.target.matches('[data-real-plan]')&&realPlanDraftCurrent()&&!rt.busy&&!rt.loading&&!rt.pending)rt.planDraft.text=e.target.value;if(e.target.matches('[data-v7-followup-question]'))rt.followupDraft={...realFollowupDraft(),question:e.target.value};});
document.addEventListener('click',async e=>{
 const button=e.target.closest('[data-v7-workflow]');if(!button||!liveReal())return;e.preventDefault();e.stopImmediatePropagation();const actId=realActId(button),actStart=Date.now(),reqStart=realReqSeq;if(rt.busy||rt.loading||rt.pending||button.disabled||rt.workflowReading){if(!button.disabled)realActNotSent(actId,'','locked');return;}
 realActHintSet(actId);
 const action=button.dataset.v7Workflow,index=Number(button.dataset.v7Index),s=rt.overview?.stage1,p=rt.overview?.project,detail=rt.paperDetail,work=realCurrent(detail)&&detail.binding?.ledger_state_sha256===s?.ledger?.state_sha256?detail.row?.work_id:null;
 const read=async(tail,property)=>{rt.workflowReading=true;try{return await realRead(tail,property);}finally{rt.workflowReading=false;}};
 try{
  if(action==='model-interrupt'){
   if(apps[0].stage!==1)return;const target=realNativeInterruptTargets()[index];if(!target||button.dataset.v7InterruptBinding!==realNativeTargetBinding(target))return;
   if(document.querySelector(`[data-v7-interrupt-confirm="${index}"]`)?.checked!==true)throw new Error(rl('请确认本次停止请求','Confirm this stop request','請確認本次停止請求'));
   const v=target.view,o=target.operation;
   return await livePost('models/native/interrupt',{revision:v.revision,index_sha256:v.index_sha256,input_version:v.input_version,action_ref:o.action_ref,action_sha256:o.action_sha256});
  }
  if(action==='followup-authorize'){
   if(apps[0].stage!==1||!realFollowupEnabled())return;const d=realFollowupDraft(),target=realFollowupTargets().find(j=>j.output_ref===d.output_ref&&j.output_sha256===d.output_sha256),m=rt.overview.models,budget=p.settings?.budgets?.model_calls;
   if(!target||!Number.isFinite(budget)||!Number.isFinite(m.calls_reserved)||budget-m.calls_reserved<1)return;
   if(document.querySelector('[data-v7-followup-consent]')?.checked!==true)throw new Error(rl('请明确授权本次内容问答','Explicitly authorize this content discussion'));
   const words=realResearcherWords('followup-authorize');if(!words)return;
   const question=realText(document.querySelector('[data-v7-followup-question]').value);rt.followupDraft={...d,question};
   const ok=realCanSend(),sent=await livePost('models/authorize',{...liveBound(),operation:'follow-up',stage:1,output_ref:target.output_ref,output_sha256:target.output_sha256,question,user_input:words,confirmed:true});realReasonDone('followup-authorize',ok);return sent;
  }
  if(action==='followup-send'){
   if(apps[0].stage!==1)return;const item=realFollowupOffers().find(x=>x.i===index);if(!item)return;const o=item.o;
   return await livePost('models/actions',{...liveBound(),offer_ref:o.offer_ref,offer_sha256:o.offer_sha256,confirmed:true});
  }
  if(action==='library-next'){
   const l=rt.library;if(!l||l.next_offset===null)return;const ref=rt.ref,basis=realBasis();rt.workflowReading=true;
   try{let page;try{page=await realAsUser(()=>liveRequest(projectPath(ref,`stage1/screening/${p.input_version}/${s.ledger.state_sha256}/${l.next_offset}/${l.projection_sha256}`)));}catch(error){if(!REAL_STALE_READS.has(error?.message))throw error;await realRestate(ref);if(ref!==rt.ref)return;rt.library=await realLoadLibrary(ref);rt.libraryError={code:error.message,afterRetry:false,reloaded:true};livePaint();return;}if(ref!==rt.ref||basis!==realBasis())return;if(page.project_ref!==ref||page.input_version!==p.input_version||page.projection_sha256!==l.projection_sha256||page.offset!==l.next_offset)throw new Error('screening-page-binding-mismatch');rt.library={...page,rows:[...l.rows,...page.rows]};livePaint();}finally{rt.workflowReading=false;}return;
  }
  if(action==='source-preview'&&work)return await realActRun(actId,'stage1/sources/works',()=>read('stage1/sources/works/'+encodeURIComponent(work),'sourceOffer'));
  if(action==='source-preview'||(action==='screen'&&!work)){realActNotSent(actId,'','record-not-current');return;}
  if(action==='source-recover-owner'){
   if(apps[0].stage!==1)return;const o=realSourceRecoveryOffer();if(!o)return;
   return await livePost('stage1/sources/recover-owner',{...liveBound(),offer_ref:o.offer_ref,offer_sha256:o.offer_sha256,confirmed:true});
  }
  if(action==='source-authorize'&&work){const o=rt.sourceOffer;if(o)realSourceOffer(o,rt.ref,work);if(o?.work_ref===work&&o.runner_connected===true&&o.offer_ref&&o.offer_sha256)return await livePost('stage1/sources/authorize',{...liveBound(),work_ref:work,offer_ref:o.offer_ref,offer_sha256:o.offer_sha256,confirmed:true});return;}
  if(action==='source-execute'){if(!realActionEnvelope(s?.source_execution))return;const g=Object.values(s.source_execution.grants||{})[index];if(g&&g.status==='authorized'&&g.input_version===p.input_version&&g.brief_sha256===p.brief_sha256&&g.expires_at*1000>Date.now()&&!Object.values(s.source_execution?.jobs||{}).some(j=>j.grant_ref===g.grant_ref))return await livePost('stage1/sources/execute',{...liveBound(),grant_ref:g.grant_ref,grant_sha256:g.grant_sha256,confirmed:true});return;}
  if(action==='screen'&&work){const decision=document.querySelector('[data-v7-screen]').value,rationale=realText(document.querySelector('[data-v7-screen-note]').value);if(!['include','exclude','pending'].includes(decision))return;return await livePost('stage1/screen',{...realLedgerBody(),work_ref:work,decision,rationale});}
  if(action==='reading-authorize'&&work){const o=realReadingOffer(detail);if(!o)return;return await livePost('models/authorize',{...liveBound(),operation:'read-paper',work_ref:work,snapshot_sha256:o.snapshot_sha256,user_input:realText(document.querySelector('[data-v7-reading-consent]').value),confirmed:true});}
  if(action==='reading-execute'){const o=realModelOffers()[index];if(realReadingExecutable(o))return await livePost('models/actions',{...liveBound(),offer_ref:o.offer_ref,offer_sha256:o.offer_sha256,confirmed:true});return;}
  if(action==='source-review'&&work)return await read('stage1/source-reading/'+encodeURIComponent(work),'readingView');
  if(action==='reading-draft'){const row=rt.modelHistory?.actions?.[index];rt.workflowReading=true;try{return await realReadDraft(row,button.dataset.v7Work??null);}finally{rt.workflowReading=false;}}
  if(action==='history-more')return await realHistoryMore(index);
  if(action==='reading-save'){
   const v=rt.readingView,o=v?.reading_review_offer;if(!realCurrent(v)||!o)return;const form=document.querySelector('[data-v7-reading-review]');if(!form.querySelector('[data-v7-reading-confirm]').checked)throw new Error(rl('请先明确确认已审阅','Confirm that you reviewed these notes'));
   const review={classification:{},findings:{},roles:v.source_mode==='saved-source-review'?v.roles:[]};for(const [group,keys]of Object.entries(realNoteFields))for(const key of keys)review[group][key]=realText(form.querySelector(`[data-v7-note="${group}.${key}"]`).value);
   const binding=v.source_mode==='saved-source-review'?{work_ref:v.work_ref,source_snapshot_sha256:v.source_snapshot_sha256}:{output_ref:v.output_ref,draft_sha256:v.draft_sha256};
   if(v.source_mode!=='saved-source-review')realDraftKeepStart(v,'stage1/reading-review',null);
   realNotesStart(v);const before=realLastPost;
   const sent=await livePost('stage1/reading-review',{...realLedgerBody(),...binding,offer_ref:o.offer_ref,offer_sha256:o.offer_sha256,review});
   realAlreadySavedSettle(before);return sent;
  }
  if(action==='claim-save'){
   const v=rt.readingView,o=v?.offers?.[index];if(!realCurrent(v)||!o)return;const get=name=>document.querySelector(`[data-v7-claim-${name}="${index}"]`).value;
   realDraftKeepStart(v,'stage1/claim',o.evidence_index);const before=realLastPost; // a field refused by realText sends nothing; the next save starts its own record
   const sent=await livePost('stage1/claim',{...realLedgerBody(),output_ref:v.output_ref,draft_sha256:v.draft_sha256,evidence_index:o.evidence_index,offer_ref:o.offer_ref,offer_sha256:o.offer_sha256,review:{claim_text:realText(get('text')),section:realText(get('section')),relation:get('relation'),evidence_level:get('level')}});
   realAlreadySavedSettle(before);return sent;
  }
  if(action==='checkpoint'&&s.ledger)return await livePost('stage1/checkpoint',realLedgerBody());
  if(action==='prepare'){
   const r=s.reading_registration;if(!s.checkpoint?.current||!realCurrent(r)||r?.status!=='ready'||r.missing_works?.length!==0||s.saved_records_connected!==true)return;
   const recovery=s.saved_records_recovery?.revision===p.revision?s.saved_records_recovery.offers?.find(o=>o.status==='ready-for-saved-records-registration'):null;
   const body={...realLedgerBody(),checkpoint_event_id:s.checkpoint.event_id};if(recovery)Object.assign(body,Object.fromEntries(['producer_key','producer_request_sha256','records_sha256','checkpoint_event_id'].map(k=>[k,recovery[k]])));
   return await livePost(recovery?'stage1/recover-delivery':'stage1/prepare-delivery',body);
  }
  if(action==='coverage-save'||action==='coverage-ack'){
   const a=s.coverage_actions,o=a?.offers?.[rt.coverageIndex];if(!o||a.held||a.ledger_state_sha256!==s.ledger?.state_sha256)return;if(action==='coverage-ack'&&(o.operation!=='receipt'||typeof wsReceiptAckReview!=='function'))return;const form=document.querySelector('[data-v7-coverage-form]'),val=selector=>form.querySelector(selector)?.value??'';let review={};
   if(o.operation==='review-work'){const entries=selector=>Array.from(form.querySelectorAll(selector));review={cluster_claims:Object.fromEntries(entries('[data-v7-cluster]').filter(n=>n.value).map(n=>[n.dataset.v7Cluster,n.value])),identity_status:val('[data-v7-identity]'),identity_claims:Object.fromEntries(entries('[data-v7-identity-claim]').map(n=>[n.dataset.v7IdentityClaim,n.value||null])),closest:form.querySelector('[data-v7-closest]').checked,rationale:realText(val('[data-v7-coverage-note]'))};if(!Object.keys(review.cluster_claims).length)throw new Error(rl('至少为一个主题选择已有证据','Choose saved evidence for at least one cluster'));}
   else if(o.operation==='receipt'&&action==='coverage-ack')review=wsReceiptAckReview(o.document,{note:val('[data-v7-coverage-note]'),reason:val('[data-v7-ack-reason]')},realText);
   else if(o.operation==='receipt'){const value=val('[data-v7-truncated]');review={truncated:value===''?null:value==='true',note:realText(val('[data-v7-coverage-note]'))};}
   else if(o.operation==='human-action'){const choice=val('[data-v7-coverage-decision]'),cluster=val('[data-v7-coverage-cluster]');if(!['accept-stop','request-cluster'].includes(choice)||(choice==='request-cluster'&&!cluster))throw new Error(rl('请明确选择覆盖决定及主题','Choose a coverage decision and required cluster'));review={action:choice,cluster_id:choice==='request-cluster'?cluster:null,user_input:realText(val('[data-v7-coverage-note]'))};}
   else if(!['open-round','close-round'].includes(o.operation))return;
   return await livePost('stage1/coverage',{...realLedgerBody(),operation:o.operation,offer_ref:o.offer_ref,offer_sha256:o.offer_sha256,review});
  }
 }catch(error){rt.error=error.message;if(rt.act&&rt.act.id===actId&&rt.act.t0>=actStart)livePaint();else if(realReqSeq!==reqStart)realActEnd(realActSet({id:actId,ref:rt.ref,tail:'',state:'fail',kind:'read',code:error.message,t0:Date.now()}),{}),livePaint();else realActNotSent(actId,'','invalid',error.message);}
},true);
// The confirmed stop request is sent by the same function the click used (kept at the end of the file: the request snapshot compares calls in order).
function realPostAgain(tail,body,ref){return livePost(tail,body,ref);}
