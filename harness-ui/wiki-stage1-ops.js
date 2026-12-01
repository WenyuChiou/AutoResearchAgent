// Wiki V1 Stage 1 "做操作" presentation (DESIGN 8.6 scope page, 8.7 run tab, 8.11 delivery).
// Presentation only: every write reuses an existing handler (data-real-action, data-live-action,
// data-v7-workflow, livePost). Reads never dispatch work. Chinese only; other languages keep the old panels.
const wsPhaseNames = v1Lazy({scope:'确认范围', planning:'检索规划', query:'查询与来源', screening:'文献筛选',
 reading:'阅读与证据', coverage:'覆盖检查', delivery:'保存交付'});
const wsTagKinds = v1Lazy({done:['✓','完成'], run:['↻','进行中'], part:['◐','部分完成'], wait:['●','等你'],
 block:['!','被拦下'], err:['✕','出错'], idle:['○','未开始']});
const wsReasons = v1Lazy({'scope-required':'还没有确认范围', 'plan-required':'还没有检索规划',
 'query-permission-required':'没有这一段的运行许可', 'screening-required':'还没有可筛选的检索结果',
 'reading-registration-required':'阅读还没完成', 'coverage-required':'覆盖检查还没开始',
 'delivery-required':'还没有生成交付', 'saved-records-unconnected':'保存记录还没接通'});
// Reasons the design defines for "consent file unusable". Codes come from the progression route.
const wsConsentBlocks = v1Lazy({
 'stage-progression-consent-required':['没带', '这次启动没有带同意书。每一步要你单独授权'],
 'stage-progression-consent-digest-differs':['核对不上', '同意书的内容和启动时登记的不一致，没有使用'],
 'stage-progression-consent-invalid':['无效', '同意书的格式不对，或没有写明已确认，没有使用'],
 'stage-progression-consent-binding-differs':['不是这个课题或这个版本', '同意书对应的是另一个课题，或这个课题的旧版本'],
 'stage-progression-consent-expired':['已过期', '同意书已过期，不会自动续期'],
 'stage-progression-consent-stage-not-covered':['没覆盖这一段', '同意书没有覆盖这一段']});
// Every status the progression route returns (fixtures/batch_reading_status_shapes.json `statuses`; running and stopped come from the
// background continuation, wiki_project_progression.py:344-348 on cc/stage1-run-grant-background-20261129).
const wsAllowedProgress = new Set(['waiting-for-project-scope','waiting-for-predecessor','not-started',
 'execution-unknown','saved','in-progress','waiting-for-spending-grant','running','stopped']);

function wsTag(kind, label) {
 const [icon, name] = wsTagKinds[kind] || wsTagKinds.idle;
 return `<span class="ws-tag ws-${kind}"><span aria-hidden="true">${icon}</span> ${esc(label || name)}</span>`;
}
function wsReadonly() {
 return (typeof canonicalReadonly === 'function' && canonicalReadonly()) ||
  (typeof wikiHomeArchiveBound === 'function' && wikiHomeArchiveBound(rt.ref));
}
// The four fixed reasons from DESIGN 8.0; checked in the order the design lists them.
function wsLock() {
 if (typeof realHoldActive === 'function' && realHoldActive()) return v1t('取源/阅读进行中，完成后再操作');
 if (rt.loading) return v1t('正在读取保存记录');
 if (rt.busy) return v1t('正在提交，请稍等');
 if (rt.pending) return v1t('上次提交的结果还没确认，先核对');
 if (rt.controlHeld) return v1t('有一条回执还没核对，先到操作历史里核对');
 return '';
}
const wsWhy = reason => `<small class="ws-why" role="note" ${reason ? '' : 'hidden'}>${esc(reason || '')}</small>`;
// A button is only clickable when no reason blocks it; the reason is always written under it. After a click the same
// place shows what happened to that click: sent and waiting, saved, refused with a plain reason, or not sent at all.
function wsBtn(label, attrs, reason, cls='') {
 const act = wsActSlot(attrs, reason);
 return `<span class="ws-btn"><button type="button" class="hs-button ${cls}" data-v1-write ${attrs} ${reason ? 'disabled' : ''}>${esc(label)}</button>${act.busy ? '' : wsWhy(reason)}${act.html}</span>`;
}
// ---------- what happened to a click (one helper for every write; the state is rt.act, set in real-runtime.js) ----------
const wsActIdPattern = /data-(v7-workflow|real-action|live-action|ws-confirm)(?:="([^"]*)")?|data-(ws-advance)\b/;
function wsActIdFromAttrs(attrs) {
 const m = wsActIdPattern.exec(String(attrs));
 return !m ? '' : m[3] ? 'ws-advance' : m[1] + '=' + (m[2] ?? '');
}
// Reason codes the services answer with on the actions of this page: [what it means, what to do next].
// The 48-code table of the history page (wikiRecBlockedReasons) is the fallback for codes not listed here.
const wsActCodes = v1Lazy({
 'stage1-library-ledger-state-stale': ['页面依据的记录已经变了（别处刚改过），这次没有保存，也没有自动重发。页面已重新读取最新状态。', '看一眼当前内容，确认后再点一次。'],
 'stage1-coverage-acknowledgment-invalid': ['确认记录的格式不对，服务没有接受。', '刷新页面后重试；仍不行需要后台看。'], // project_stage1_coverage.py:309
 'stage1-coverage-acknowledgment-reason-invalid': ['服务认为理由太敷衍（重复字符或词太少），没有保存。', '用几个不同的词或几句话写清为什么前面的结果就够了，再点一次。'], // project_stage1_coverage.py:314
 'truncation-acknowledgment-human-only': ['只有研究者本人能确认截断；这次确认不是从研究者自己的页面发出的（例如代理的自动记账），服务没有接受，也没有写入。', '在这个页面上由你本人勾选确认并写明理由。'], // project_stage1_coverage.py receipt branch, the Host human-only rule (#604); known here ahead of the backend
 'stage1-ledger-state-stale': ['页面依据的记录已经变了（别处刚改过），这次没有保存，也没有自动重发。页面已重新读取最新状态。', '看一眼当前内容，确认后再点一次。'],
 'project-source-consent-required': ['这个课题保存范围时没有同意读取公开来源，所以不能取源；范围版本目前不能修改（需要后台）。', '要继续取源，需要后台修改范围，或新建一个课题并把两项同意都勾上。'],
 'stage1-screening-decision-invalid': ['筛选决定的值不对：只能是纳入、排除或待定。', '选纳入、排除或待定之一，再点一次。'],
 'paper-read-superseded': ['页面在读取这篇论文的途中自动刷新了，这次读到的结果没有采用。这是读取，没有写入任何东西。', '再点一次这篇论文。'],
 'read-discarded': ['这次读到的结果因为页面状态在途中变了而没有采用。这是读取，没有写入任何东西。', '再点一次。'],
 'stage1-screening-work-unavailable': ['这篇论文现在不在候选里。', '点「刷新进度」，读完后重新点这篇论文。'],
 'stage1-screening-decision-differs': ['已保存的筛选记录和页面看到的不一致。', '点「刷新进度」，核对后再决定。'],
 'stage1-screening-history-differs': ['已保存的筛选记录和页面看到的不一致。', '点「刷新进度」，核对后再决定。'],
 'stage1-screening-library-binding-differs': ['已保存的筛选记录和页面看到的不一致。', '点「刷新进度」，核对后再决定。'],
 'model-permit-expired': ['模型授权已经过期，授权只在设定的时间内有效。', '重新授权一次，再运行。'],
 'model-permit-call-budget-exhausted': ['这次授权允许的调用次数已经用完。', '再授权一次，再运行。'],
 'query-ledger-capacity-exhausted': ['这次检索没有发出：检索台账（这个课题存放检索记录的目录）已接近大小上限，再发一条查询会写不下它的新记录，所以服务在发出之前就拒绝了。没有向任何检索来源发出请求，原有记录没有改动。这次仍然占用了 1 次检索名额，预留的秒数也没有退还。', '不要重复点。上限写死在程序里（约 2 GB、4096 个文件，发送前还要留出 64 MB、256 个文件的余量），页面里没有调整它的入口，换更小的查询批次也没用。需要后台处理这个课题的检索台账，或新建一个课题。'],
 'query-permit-budget-or-expiry': ['检索授权不能用了：额度用完、已过期或快过期，或这次的返回条数超出了授权的上限。', '重新授权已保存查询。'],
 'project-query-snapshot-semantics-differ': ['保存的输入和当前配置不一致，不能继续。', '这一步需要后台处理；原始记录里有具体差异。'],
 'query-unreconciled-action': ['上一条查询的意图还没有完成落账，所以不能发下一条。', '等几秒，点「刷新进度」；仍不行就到操作历史核对上一条的结果。'],
 'origin-or-host-rejected': ['服务拒绝了这次请求：页面不是从 Wiki 服务打开的。', '用启动脚本打印的地址重新打开页面。'],
 'cross-site-rejected': ['服务拒绝了这次请求：页面不是从 Wiki 服务打开的。', '用启动脚本打印的地址重新打开页面。'],
 'credential-rejected': ['服务不接受页面带的访问凭据。', '用启动脚本打印的地址重新打开页面。'],
 'credential-required': ['页面没有带访问凭据。', '用启动脚本打印的地址重新打开页面。'],
 'intake-text-required': ['这一项文字不能为空：服务要求每个筛选决定都写一句理由。', '写一句理由（不超过 4096 字节）后再点一次。'],
 'intake-text-too-large': ['这一项文字太长，超过了 4096 字节。', '缩短后再点一次。'],
 'input-file-bound': ['账本太大（超过 64 MiB），后台目前不能恢复所有权，需要后台修复。', '这个课题现在没法恢复所有权；需要后台修复，或重开课题。'],
 'project-query-owner-offer-differs': ['恢复提议已经变了，这次没有恢复。', '点「刷新进度」读到新的提议后再试。'],
 'project-query-owner-already-open': ['这个课题的检索所有权已经在用了，不需要再恢复。', '点「刷新进度」确认当前状态。'],
 'project-query-bootstrap-not-completed': ['这个课题的「准备查询运行」还没有完成（不是唯一一个已完成的作业），所以恢复不了所有权。', '需要后台处理，或重开课题。'],
 'project-query-bootstrap-saved-observation-differs': ['已保存的准备记录和这个课题对不上，不能恢复所有权。', '需要后台核对，或重开课题。'],
 'project-query-bootstrap-registration-differs': ['检索环境的登记和授权对不上，不能恢复所有权。', '需要后台核对，或重开课题。'],
 'project-query-bootstrap-binding-differs': ['执行版本或来源绑定对不上，不能恢复所有权。', '需要后台核对；换过程序版本后授权会作废，可能要重开课题。'],
 'project-query-seal-expired': ['检索授权已经过期，不能恢复所有权。', '重新授权后再试，或重开课题。'],
 'project-query-explicit-action-required': ['这次请求缺少明确的确认或格式不对，服务没有接受。', '刷新页面后重试；仍不行需要后台看。'],
 'stage-input-shape': ['账本输入的格式不对，后台目前不能恢复所有权，需要后台修复。', '需要后台修复，或重开课题。'],
 'saved-view-readonly': ['这是历史归档，不能在这里改。', '回到当前课题再操作。']});
function wsActReasonFor(code) {
 if (/^coverage-schema/.test(code)) return [v1t('修订没有通过校验。服务给的原文：{raw}。校验每次只报第一个不合格项，改好这一处后可能还会露出下一处。', {raw: code}), v1t('按原文改好，再点一次「校验并保存修订」。')];
 if (Object.hasOwn(wsActCodes, code)) return wsActCodes[code];
 if (typeof wikiRecBlockedReasons !== 'undefined' && wikiRecBlockedReasons.has(code)) return [v1t(wikiRecBlockedReasons.get(code)), ''];
 return null;
}
// No code of ours: say what kind of failure it was, from where the request stopped.
function wsActKind(kind) {
 if (kind === 'refused') return [v1t('这次操作没有完成，服务拒绝了这次提交；已保存的内容没有丢，原因见下面的技术细节。'), v1t('看技术细节里的原因，改正后再点一次。')];
 if (kind === 'read') return [v1t('这次读取没有完成；已经读到的内容没有丢，原因见下面的技术细节。'), v1t('点「刷新进度」重新读取，仍不行就看技术细节里的原因。')];
 if (kind === 'not-sent') return [v1t('页面没有发出这次请求（当前语言缺少说明），请切到简体中文再操作。'), ''];
 return [v1t('结果未知：这次提交没有得到服务确定的回应，不会自动重发，原因见下面的技术细节。'), v1t('先点「刷新进度」或到操作历史核对有没有保存，再决定要不要重试。')];
}
function wsActNotSent(a, reason) {
 const lock = typeof wsLock === 'function' ? wsLock() : '';
 if (a.why === 'locked') {
  if (!lock) return [v1t('刚才那次点击没有发出，当时页面正在读取或保存。'), ''];
  return [v1t('这次点击没有发出：{why}', {why: lock}), ''];
 }
 if (a.why === 'blocked') return reason ? [v1t('这次点击没有发出：{why}', {why: a.detail || v1t('现在不能做这一步')}), ''] : [v1t('刚才那次点击没有发出，当时这个按钮不能点。'), ''];
 const table = {
  'offer-missing': [v1t('服务当时没有给出这个操作'), v1t('先点「刷新进度」，读完后再看这个按钮能不能点。')],
  'record-not-current': [v1t('这篇的保存记录已经不是最新的'), v1t('先点左边这篇论文重新读取，再操作。')],
  'reason-required': [v1t('没有写授权理由，或没有勾选确认'), v1t('在这张授权卡里写下理由并勾选确认，再点。')],
  invalid: [v1t('填的内容没通过检查：{detail}', {detail: a.detail || ''}), v1t('改好后再点一次。')],
  guard: [v1t('页面没有发出这次请求，原因见卡片上的提示'), v1t('按提示处理后再点。')]};
 const [why, next] = table[a.why] || table.guard;
 return [a.why === 'invalid' || a.why === 'guard' ? why : v1t('这次点击没有发出：{why}', {why}), next];
}
function wsActDone(a) {
 if (a.id === 'v7-workflow=coverage-ack') return v1t('已保存：这条查询靠确认通过、不完整（只读了前面的结果）。');
 if (a.tail === 'stage1/screen') {
  const want = a.decision, label = wsScreenNames[want] || want, row = a.work ? wsLibraryRowFor(a.work) : null, now = row?.screening_status;
  if (!now) return v1t('已保存：{what}', {what: label});
  if (now === want) return v1t('已保存：{what}（服务读回的也是这个）', {what: label});
  return v1t('已保存，但服务读回的是「{now}」，和你选的「{want}」不同，请核对', {now: wsScreenNames[now] || now, want: label});
 }
 if (a.tail === 'stage1/sources/works') return v1t('已读取来源获取条件。');
 if (a.tail === 'stage1/query-execute') return v1t('已保存：执行当前查询已登记。查询结果稍后会出现在上面的查询表里。');
 if (a.tail === 'compile') return v1t('已保存修订，校验通过。');
 if (a.tail === 'confirm' || a.tail === 'stage1/initialize') return v1t('范围已保存。');
 return v1t('已保存（服务读回确认）。');
}
// A long job is running and the page has paused its automatic refresh: the same sentence the in-flight card gives.
function wsLongPause() { return typeof realLongPauseNote === 'function' ? realLongPauseNote() : null; }
function wsLongPauseText() { const n = wsLongPause(); return v1t('作业进行中，为避免干扰暂停自动刷新，预计 {n} 秒后查看结果{est}。想现在看，点「刷新进度」。', {n: n.seconds, est: n.estimated ? v1t('（页面估计，服务没有给出作业上限）') : ''}); }
// The "look now" button. While a source fetch or reading is in flight, a click only asks (rt.refreshConfirm); the read waits for the answer.
function wsRefreshAsk() {
 return rt.refreshConfirm ? `<span class="ws-refresh-confirm" role="alertdialog" data-ws-refresh-confirm-box>${esc(v1t('现在读取可能打断正在进行的取源/阅读并使其失败，确定吗？'))} <button type="button" class="hs-button" data-ws-refresh-confirm="yes">${esc(v1t('确定读取'))}</button> <button type="button" class="hs-button" data-ws-refresh-confirm="no">${esc(v1t('取消'))}</button></span>` : '';
}
function wsRefreshBtn() {
 return wsBtn(v1t('刷新进度'), 'data-live-action="refresh"', rt.loading ? v1t('正在读取保存记录') : '') + wsRefreshAsk();
}
// One bar at the top while a hold is on: what is paused, for how long (it counts down), the look-now button with its confirm, and, when the
// hold was found by a read the page made itself (page opened or refreshed while a job ran), what that read may have done.
function realHoldBar(){
 const note=realLongPauseNote();
 if(!note)return '';
 // Only batch readings hold (REAL_LONG_POLICY.batch): their end comes from the status reads, not from a clock, so no countdown to the
 // grant expiry (up to 3 hours); failed status reads are said (real-runtime.js realBatchProbe, review-601 P1-1, P2-1).
 if(note.batch){
  const unreadable=note.unreadable?`<p class="wiki-s1-muted" role="status" data-ws-hold-unreadable>${esc(v1t('读不到进度，后台可能仍在运行。页面保持暂停，稍后自动再读。'))}</p>`:'';
  return `<section class="ws-hold-bar" role="status" data-ws-hold-bar data-ws-hold-batch${rt.bootHeld?' data-ws-boot-held':''}>${wsTag('run',v1t('正在等结果'))} ${esc(v1t('后台批量阅读在跑，停下后自动恢复读取（页面每几秒读一次进度）。'))} ${rt.bootHeld?wsBtn(v1t('现在查看'),'data-live-action="refresh"'):wsRefreshBtn()}${wsRefreshAsk()}${unreadable}</section>`;
 }
 const n='\u0001',text=esc(v1t('作业进行中，为避免干扰暂停自动刷新，预计 {n} 秒后查看结果{est}。想现在看，点「刷新进度」。',{n,est:note.estimated?v1t('（页面估计，服务没有给出作业上限）'):''})).replace(n,`<span data-ws-hold-until="${note.until}">${note.seconds}</span>`);
 const after=note.afterRead?`<p class="wiki-s1-muted" data-ws-hold-after>${esc(v1t('刚才这次读取可能已经打断了这个取源/阅读。如果它失败了，作业会显示「结果未知」，不会自动重试，页面上也没有能走通的恢复办法：取源失败后，这个服务之后的取源都会被拒，目前需要重启服务；服务重启后取源的所有权也恢复不了，目前只能新建课题再取。阅读失败的，在模型任务记录里核对，不会自动重试。'))}</p>`:'';
 const stop=rt.stopConfirm?`<p class="ws-refresh-confirm" role="alertdialog" data-ws-stop-confirm-box>${esc(rt.stopConfirm==='close'?v1t('结束这条未派发记录；这次请求本身可能打断同时进行的取源'):v1t('停止正在运行的模型任务；这次请求本身可能打断同时进行的取源'))} <button type="button" class="hs-button" data-ws-stop-confirm="yes">${esc(v1t('确定发出'))}</button> <button type="button" class="hs-button" data-ws-stop-confirm="no">${esc(v1t('取消'))}</button></p>`:'';
 // a read the page started by itself and the gate held: a status line, never a dialog (real-gate.js realGateHeld)
 const auto=rt.autoReadHeld?`<p class="wiki-s1-muted" role="status" data-ws-auto-held>${esc(v1t('已暂停自动读取'))}</p>`:'';
 const unknown=note.unknown?`<p class="wiki-s1-muted" role="status" data-ws-hold-unknown>${esc(v1t('有一个未识别类型的作业在进行'))}</p>`:'';
 // F5 while a hold record is valid: the page's first read (the project list) was held, so there is no project yet. The bar does not need
 // one: it says what is paused and for how long, and 「现在查看」 asks before it runs the held first read (runtime.js liveBoot).
 if(rt.bootHeld){
  const boot=esc(v1t('有取源/阅读在进行，已暂停读取，预计 {n} 秒后恢复',{n})).replace(n,`<span data-ws-hold-until="${note.until}">${note.seconds}</span>`);
  return `<section class="ws-hold-bar" role="status" data-ws-hold-bar data-ws-boot-held>${wsTag('run',v1t('正在等结果'))} ${boot} ${wsBtn(v1t('现在查看'),'data-live-action="refresh"')}${wsRefreshAsk()}${stop}${unknown}</section>`;
 }
 return `<section class="ws-hold-bar" role="status" data-ws-hold-bar>${wsTag('run',v1t('正在等结果'))} ${text} ${wsRefreshBtn()}${stop}${unknown}${auto}${after}</section>`;
}
function realHoldMount(app){
 try{
  const old=app.el.querySelector('[data-ws-hold-bar]');if(old&&old.remove)old.remove();
  const html=realHoldBar();
  if(html){const host=app.el.querySelector('.hs-content')||app.el;if(typeof host.insertAdjacentHTML==='function')host.insertAdjacentHTML('afterbegin',html);}
 }catch(_){}
}
// Writes that run the backend's full ledger validation under the intake lock (1-2 minutes on real data). Named by the request tail
// (the request kinds of runtime.js liveReceiptBound plus the delivery steps); models/authorize only for a paper reading.
// stage1/reading-review registers the notes through project_stage1_records.py register_reading, which replays the ledger
// (project_stage1.py _ledger) under the intake lock like stage1/claim.
const WS_HEAVY_WRITES = new Set(['models/actions', 'stage1/claim', 'stage1/source-claim', 'stage1/reading-review', 'stage1/coverage', 'stage1/checkpoint', 'stage1/prepare-delivery', 'stage1/recover-delivery', 'stage1/deliver']);
function wsHeavyWrite(a) { return WS_HEAVY_WRITES.has(a.tail) || (a.tail === 'models/authorize' && a.operation === 'read-paper'); }
// The second line of a slow write: what kind of wait it is (no promised duration) and the seconds waited so far, which count up on the
// page (real-runtime.js, data-ws-act-since).
function wsActSlowText(a) {
 const n = '\u0001', t0 = Number(a.t0) || Date.now(), waited = Math.max(0, Math.floor((Date.now() - t0) / 1000));
 const wait = esc(v1t('已等待 {n} 秒', {n})).replace(n, `<span data-ws-act-since="${t0}">${waited}</span>`);
 return `${esc(wsHeavyWrite(a) ? v1t('这类写入要做完整校验，可能需要一两分钟。请不要重复点。') : v1t('服务较忙，仍在等待。请不要重复点。'))} ${wait}`;
}
// Refusals that only say the thing is already saved (real-runtime.js REAL_ALREADY_SAVED): shown as an outcome, not as an error.
const wsActAlready = v1Lazy({'saved-reading-entry-already-registered': '这篇的阅读笔记已经登记过了，不用再保存。', 'stage1-claim-evidence-already-reviewed': '这条证据已经审阅过了'});
const wsActIsAlready = a => a?.state === 'fail' && Object.hasOwn(wsActAlready, String(a.code ?? ''));
function wsActText(a, reason) {
 if (a.state === 'busy') return `${wsTag('run')} ${esc(v1t('正在提交，请稍等'))}${a.slow ? ' ' + wsActSlowText(a) : ''}${a.again ? ' ' + esc(v1t('刚才又点了一下，没有再发；上一次提交的结果会显示在这里。')) : ''}`;
 if (a.state === 'done' && ['dispatched', 'queued', 'accepted'].includes(a.outcome) && wsLongPause()) return `${wsTag('run', v1t('正在等结果'))} ${esc(wsLongPauseText())} ${wsRefreshBtn()}`;
 if (a.state === 'done' && a.waiting) return `${wsTag('run', v1t('正在等结果'))} ${esc(v1t('正在等结果：服务已收下这次提交，页面会定期读一次进度（已读 {n} 次），出结果后这行会消失。不要重复点。', {n: a.reads || 1}))}`;
 if (a.state === 'done' && a.waitTimedOut) return `${wsTag('block', v1t('还没有结果'))} ${esc(v1t('等了 {n} 分钟（作业暂停读取的时间不算），结果仍然没有出现：服务还没有给出这次提交的结果，页面不再为这次提交自动读取。不会自动重发；点「刷新进度」再读一次，或稍后回来看。', {n: a.waitMinutes || 5}))} ${wsRefreshBtn()}`;
 if (a.state === 'done' && a.outcome === 'queued') return `${wsTag('part', v1t('已排队'))} ${esc(v1t('已排队：服务把这次提交排进了队列，还没有开始执行。点「刷新进度」看进展，不要重复点。'))}`;
 if (a.state === 'done' && a.outcome === 'dispatched') return `${wsTag('run', v1t('已派发'))} ${esc(v1t('已派发，正在等结果：服务已把这次查询派出去，结果出来后才会入账。进度见上面「有一条动作还没有结果」，不要重复点。'))}`;
 if (a.state === 'done' && a.outcome === 'unsent') { const [reason, next] = wsActReasonFor(String(a.code ?? '')) || [v1t('这次检索没有发出：服务在发出之前就拒绝了，没有向检索来源发出请求。'), v1t('看技术细节里的原因码，处理后再点一次。')]; return `${wsTag('block', v1t('没有发出'))} ${esc(reason)}${next ? ' ' + esc(v1t('下一步：{next}', {next})) : ''}<details class="ws-tech"><summary>${v1t('技术细节')}</summary><code>${esc(String(a.code ?? ''))}</code></details>`; }
 if (a.state === 'done' && a.outcome === 'unknown') return `${wsTag('block', v1t('结果未知'))} ${esc(v1t('结果未知：服务回应了，但没有确认结果。不会自动重发，先点「刷新进度」或到操作历史核对。'))}`;
 if (a.state === 'done' && a.outcome === 'accepted') return `${wsTag('part', v1t('已受理'))} ${esc(v1t('已受理，结果待确认：服务收下了这次提交，还没给出最终结果。先点「刷新进度」确认，不要重复点。'))}`;
 if (a.state === 'done') return `${wsTag('done')} ${esc(wsActDone(a))}${a.note ? ' ' + esc(v1t('但刷新最新状态时出了问题：{why}', {why: a.note})) : ''}`;
 if (a.state === 'not-sent') { const [why, next] = wsActNotSent(a, reason); return `${wsTag('block')} ${esc(why)}${next ? ' ' + esc(v1t('下一步：{next}', {next})) : ''}`; }
 if (wsActIsAlready(a)) return `${wsTag('done', v1t('已保存过'))} ${esc(wsActAlready[a.code])}<details class="ws-tech"><summary>${v1t('技术细节')}</summary><code>${esc(String(a.code))}</code></details>`;
 if (a.state === 'fail') {
  const code = String(a.code ?? ''), [reason, next] = wsActReasonFor(code) || (a.tail === 'stage1/query-restore-owner' && /^[a-z][a-z0-9-]*$/.test(code) ? [v1t('恢复没有完成。服务给的原因码：{code}', {code}), v1t('把这个原因码交给后台；它也在技术细节里。')] : wsActKind(a.kind));
  return `${a.kind === 'submit' && !wsActReasonFor(code) ? wsTag('block', v1t('结果未知')) : wsTag('err')} ${esc(reason)}${next ? ' ' + esc(v1t('下一步：{next}', {next})) : ''}<details class="ws-tech"><summary>${v1t('技术细节')}</summary><code>${esc(code)}</code></details>`;
 }
 return '';
}
// A fold that holds a button must not hide what happened to its click: it stays open while its action's record is on the page.
function wsActShown(ids) { const a = rt.act; return !!(a && a.ref === rt.ref && ids.includes(a.id)); }
function wsActSlot(attrs, reason) {
 const a = rt.act;
 if (!a || a.ref !== rt.ref || !a.id || a.id !== wsActIdFromAttrs(attrs)) return {html: '', busy: false};
 if ((a.outcome === 'dispatched' || a.outcome === 'queued') && a.state === 'done' && !a.waiting && !a.waitTimedOut && !wsInflight() && !wsLongPause()) return {html: '', busy: false}; // it has finished: the page shows the result, not the wait
 const html = wsActText(a, reason);
 const shown = wsActIsAlready(a) ? 'done' : a.state;
 return html ? {html: `<small class="ws-act ws-act-${shown}" role="${shown === 'busy' || shown === 'done' ? 'status' : 'alert'}" data-ws-act="${shown}">${html}</small>`, busy: a.state === 'busy'} : {html: '', busy: false};
}
// A read that did not give the page what it needs (the paper record, the candidate list) says so where the result would be.
function wsReadError(err) {
 const code = String(err.code ?? '');
 const [reason, next] = code === 'paper-selection-gone' ? [v1t('之前选中的论文已经不在候选里了，请重新选一篇。'), ''] : /^stage1-library-.*-stale$/.test(code)
  ? [v1t('页面依据的记录刚变了，页面自动重新读取了一次，仍然对不上。'), v1t('点「刷新进度」，读完后再点这篇论文。')]
  : wsActReasonFor(code) || wsActKind('read');
 return `<div class="live-error ws-err" role="alert" data-ws-read-error>${wsTag('err')} ${esc(reason)}${next ? ' ' + esc(v1t('下一步：{next}', {next})) : ''}
 <div class="ws-actions">${wsRefreshBtn()}</div>
 <details class="ws-tech"><summary>${v1t('技术细节')}</summary><code>${esc(code)}</code></details></div>`;
}
const wsArchiveText = '这是历史归档，不能在这里改。';
function wsArchiveNote() { return `<p class="wiki-s1-muted">${v1t(wsArchiveText)}</p>`; }

// ---------- progression (auto-advance) readback ----------
// The cache is per project and input version. It is read again when the project revision changes, and every WS_PROG_POLL_MS while
// the answer is live (running, in-progress): a background attempt starting or ending does not change the revision, so a cache keyed
// by revision showed 「running」 forever. The backend says to poll 5-10 s, always re-request, and redraw only when status_version
// changes (batch-reading-status-fields-1129.md; status_version wiki_project_progression.py:315-332, set on the answer at :398).
function wsProgKey() { return JSON.stringify([rt.ref, rt.overview?.project?.input_version]); }
const WS_PROG_POLL_MS = 8000;
const WS_PROG_LIVE = ['running', 'in-progress'];
let wsProgTimer = null;
function wsProg() {
 const cache = rt.wsProg;
 return cache && cache.key === wsProgKey() ? cache : null;
}
function wsProgLive(cache) { return cache?.state === 'read' && WS_PROG_LIVE.includes(cache.value?.status); }
// A read that failed (network, 5xx) is retried with a back-off: 8, 16, 32, then at most 60 s (review-601 P2-1); a 4xx answer is final.
const WS_PROG_BACKOFF_MAX_MS = 60000;
function wsProgInterval(cache) { const n = cache?.failures || 0; return n ? Math.min(WS_PROG_POLL_MS * 2 ** (n - 1), WS_PROG_BACKOFF_MAX_MS) : WS_PROG_POLL_MS; }
function wsProgRetrying(cache) { return wsProgLive(cache) || cache?.state === 'held' || (cache?.state === 'error' && cache.failures > 0); }
// Due for a re-read: never read, another revision, or a live / held / failed answer older than its interval.
function wsProgDue(cache) {
 if (!cache) return true;
 if (cache.state === 'loading') return false;
 if (cache.revision !== rt.overview?.project?.revision) return true;
 return wsProgRetrying(cache) && Date.now() - (cache.at || 0) >= wsProgInterval(cache);
}
function wsProgSchedule() {
 if (wsProgTimer) { clearTimeout(wsProgTimer); wsProgTimer = null; }
 const cache = wsProg();
 if (wsProgRetrying(cache)) wsProgTimer = setTimeout(() => { wsProgTimer = null; wsProgLoad(); }, wsProgInterval(cache));
}
// A failed read while the last answer was a running batch keeps that answer (and so the hold), marked unreadable; otherwise an error
// that will be retried. Neither is shown as success, and neither releases the hold (real-runtime.js realBatchSettled).
function wsProgFailed(old, key, code) {
 const failures = (old?.failures || 0) + 1;
 return wsProgLive(old) ? {...old, unreadable:true, failures, failCode:code} : {key, state:'error', code, failures};
}
// Tell the long-job policy about a background batch reading (renderer/src/real-runtime.js, REAL_LONG_POLICY.batch).
function wsProgHold() { if (typeof realBatchSync === 'function') realBatchSync(); }
async function wsProgLoad(force=false) {
 const key = wsProgKey(), ref = rt.ref, revision = rt.overview?.project?.revision;
 const old = rt.wsProg?.key === key ? rt.wsProg : null;
 // No overview yet (its read was held, after F5 or a project switch): the batch status is read from the hold record instead.
 if (ref && !rt.overview?.project && typeof realBatchProbe === 'function') realBatchProbe();
 if (!ref || !rt.overview?.project || (!force && !wsProgDue(old))) return;
 // Keep showing the last answer while it is read again: no flash of 「读取中」 every few seconds.
 rt.wsProg = old?.state === 'read' ? {...old, state:'read', reloading:true} : {key, state:'loading'};
 if (old?.state === 'read') rt.wsProg.at = Date.now();
 let next;
 try {
  // /v7-case.json says whether the Host registered the route (run_v9_progression.py). A Host that says no is not asked: the
  // browser would log a 404 for every revision. A Host that does not say (an older one) is still probed.
  if (rt.meta?.stage_progression_registered === false) { rt.wsProg = {key, state:'absent', revision}; livePaint(); return; }
  const response = await fetch(projectPath(ref,'progression'), {headers:{Authorization:'Bearer '+window.RESEARCH_PROJECTS.credential},
   cache:'no-store', credentials:'same-origin'});
  const value = await response.json().catch(() => ({}));
  if (response.status === 404) next = {key, state:'absent'};
  else if (response.ok && wsAllowedProgress.has(value.status)) next = {key, state:'read', value};
  else if (response.status >= 500) next = wsProgFailed(old, key, value.error || 'HTTP ' + response.status);
  else next = {key, state:'error', code:value.error || 'HTTP ' + response.status};
 } catch (error) {
  // The long-job gate (renderer/src/real-gate.js) held the read back: keep the last answer and try again later.
  // A write in flight (real-gate.js realWriteHoldBlocks) holds it too; an error answer (a failed advance) is kept, not replaced.
  next = error?.v1Held ? (old?.state === 'read' || old?.state === 'error' ? {...old} : {key, state:'held', by:error.v1HeldBy === 'write' ? 'write' : 'job'}) : wsProgFailed(old, key, String(error.message || error));
 }
 if (ref !== rt.ref || wsProgKey() !== key) return;
 next.revision = revision; next.at = Date.now();
 delete next.reloading;
 const same = old?.state === 'read' && next.state === 'read' && typeof next.value.status_version === 'string' &&
  next.value.status_version === old.value?.status_version && next.value.status === old.value?.status;
 rt.wsProg = next;
 wsProgHold();
 wsProgSchedule();
 if (!same) livePaint();
}
// The only write on this page that bypasses livePost: the route accepts exactly three body fields.
async function wsAdvance() {
 const trigger = (typeof v1Trigger === 'function' ? v1Trigger() : null);
 const p = rt.overview?.project, ref = rt.ref;
 if (!p || wsLock() || wsReadonly()) return;
 if (typeof v1Precheck === 'function' && v1Precheck(projectPath(ref,'progression'), trigger)) return;
 rt.busy = true; rt.error = ''; livePaint();
 let outcome;
 try {
  const value = await liveRequest(projectPath(ref,'progression'), {input_version:p.input_version, brief_sha256:p.brief_sha256, confirmed:true}, trigger);
  outcome = {key:wsProgKey(), state:'read', value};
 } catch (error) {
  outcome = {key:wsProgKey(), state:'error', code:error.message};
 }
 rt.busy = false;
 rt.wsProg = outcome;
 // A running answer (the background branch answers at once, wiki_project_progression.py:479-491): the batch hold starts now and the
 // overview read is skipped, since it would meet the first source fetch the run starts. The status poll reads the revision later.
 if (outcome.state === 'read' && outcome.value?.status === 'running') {
  rt.wsProg = {...outcome, revision:p.revision, at:Date.now()};
  wsProgHold(); wsProgSchedule(); livePaint();
  return;
 }
 await liveRefresh(ref, {list:true});
 // The answer stands for the revision the refresh just read; a background run it started is then polled (wsProgSchedule).
 rt.wsProg = {...outcome, key:wsProgKey(), revision:rt.overview?.project?.revision, at:Date.now()};
 wsProgHold(); wsProgSchedule(); livePaint();
 // Network or server failure: read the state again at once so 「结果未确认」 and its check button appear (review P2-6).
 if (outcome.state === 'error' && typeof wsProgLoad === 'function') wsProgLoad(true);
}
// ---------- batch reading (Stage 1 background continuation) ----------
// Shapes: fixtures/batch_reading_status_shapes.json (backend cc/stage1-run-grant-background-20261129 @ 24f27d1e, PR #599). The values below are
// the backend's; test_batch_reading_status_shapes.py checks them against the backend code.
// run.resume_blocked.code and a refused POST's error (wiki_project_progression.py:372, :375; wiki_progression_attempts.py:118, :124;
// wiki_project_progression_http.py:29-32, :652, :658).
const wsResumeBlocked = v1Lazy({
 'stage-progression-attempt-running': '后台正在跑。',
 'stage-progression-claim-unsettled': '派发记录本身是失败或结果未知，要先核对，不能当成已开始。',
 'stage1-run-resume-outcome-unknown': '有一篇的模型调用或取原文结果未知，要先核对（或证明从没发出并退役），不会重发。',
 'stage1-run-resume-blocked-same-stop': '最近 3 次续跑都一开始就停在同一篇、同一原因，而且什么都没变。先处理这一篇：核对或退役它的作业、改额度，或换新版本。',
 'stage1-run-resume-attempts-exhausted': '这个课题版本已经开始过 32 次，到上限了。',
 'stage1-run-grant-actions-exhausted': '运行许可的动作数用完了，要新的运行许可。',
 'stage1-run-grant-unavailable': '还没有运行许可。',
 'stage1-run-grant-stale': '运行许可绑的是课题的旧版本。',
 'stage1-run-grant-expired': '运行许可已过期，不会自动续期。',
 'stage1-run-grant-revoked': '运行许可已撤销。',
 'stage1-run-grant-verification-required': '运行许可要重新核对，现在不能续跑。'}); // :648 fallback when the grant summary has no reason
// run.stop.reason (wiki_project_progression_http.py:443, :447, :450, :474; wiki_progression_attempts.py:149, :229, :266, :316;
// wiki_project_progression.py:356; the native loop's own reasons project_stage1_continuation.py:362, :416, :446). Others show the code.
const wsStopReasons = v1Lazy({
 'no-next-action': '没有下一步可做了（许可没勾的操作也会停在这里）。',
 'host-stopped': '服务关闭时，在两步之间停下了。',
 'host-stopped-before-step-boundary': '服务停下时正在跑的那一步可能已经完成了；续跑时会先检查它，结果未知就不续跑、不重发。',
 'host-restarted': '服务重启过，上一次尝试没有跑完。',
 'attempt-failed': '这次尝试意外出错，错误类型见技术细节。',
 'attempt-record-missing': '这是旧版同步推进留下的记录，没有尝试记录。',
 'deadline-exhausted': '运行许可的时间用完了。',
 'grant-action-limit-exhausted': '运行许可的动作数用完了。',
 'stale-frontier': '中途有别的写入插进来，停下了。',
 'handler-failed': '某一步报错，错误码见技术细节。'});
function wsStopText(stop) {
 const reason = String(stop?.reason ?? '');
 if (Object.hasOwn(wsStopReasons, reason)) return wsStopReasons[reason];
 if (reason.startsWith('durable-action-')) return v1t('有一篇的模型阅读或取原文失败了，或结果未知。');
 // wiki_project_progression.py:366 reason dispatch-claim-<status of the claim receipt>
 if (reason.startsWith('dispatch-claim-')) return v1t('派发记录本身是失败或结果未知，后台没有开始。');
 return v1t('后台在这一步停下，原因代码见技术细节。');
}
// Between two whole sentences: a space in English, nothing after a Chinese full stop.
const wsGap = () => (v1Locale() === 'en' ? ' ' : '');
const wsNum = value => Number.isSafeInteger(value) ? String(value) : v1t('未提供');
// Progress lines from run (papers wiki_project_progression_http.py:633-641, current_step :595-600, budget :614-632, time_estimate :44-65).
// The agent counts are adoptions under this grant only; each is marked like the delivery marks it (#589, v1ReviewTag).
function wsBatchDetail(value) {
 const run = value?.run || {}, papers = run.papers || {}, budget = run.budget || {}, step = run.current_step, est = run.time_estimate;
 const rows = [
  v1t('模型阅读已完成 {done} 篇 · 已登记阅读 {registered} / {total} 篇', {done: wsNum(papers.done), registered: wsNum(papers.readings_registered), total: wsNum(papers.total_known)}),
  v1t('代理写下的筛选决定 {d} 条、待定观察 {p} 条、证据主张 {c} 条，都标为 {tag}', {d: wsNum(papers.agent_screening_decisions), p: wsNum(papers.agent_pending_decisions), c: wsNum(papers.agent_evidence_claims), tag: v1ReviewTag('agent-unreviewed')})];
 if (step && typeof step === 'object') rows.push(v1t('最近一步：{op} · {status}', {op: `<code>${esc(step.operation ?? '')}</code>`, status: `<code>${esc(step.status ?? '')}</code>`}));
 if (budget.actions) rows.push(v1t('许可动作 {used} / {max} · 许可剩余 {left} 秒', {used: wsNum(budget.actions.used), max: wsNum(budget.actions.max), left: esc(Number.isFinite(budget.grant?.remaining_seconds) ? Math.floor(budget.grant.remaining_seconds) : v1t('未提供'))}));
 if (est && Number.isFinite(est.estimated_seconds)) rows.push(v1t('估计还要约 {n} 分钟（假设每篇约 5 分钟，没有用真实数据测过；只提示，不拦）', {n: Math.ceil(est.estimated_seconds / 60)}));
 return `<ul class="ws-conn-sub" data-ws-batch>${rows.map(row => `<li>${row}</li>`).join('')}</ul>`;
}
// Stopping the service does not wait for the step: BackgroundAttempts.close waits JOIN_SECONDS = 10 (wiki_progression_attempts.py:24,
// :283-321, PR #599 @ 24f27d1e); a step still running is recorded host-stopped-before-step-boundary (:316), its outcome may be unknown and
// then blocks the resume (stage1-run-resume-outcome-unknown, wiki_project_progression_http.py:656-658). So the card promises neither.
function wsBatchRunning(value) {
 const attempt = value?.run?.attempt;
 return {kind:'run', label:v1t('后台在跑'), text:v1t('后台正在按运行许可逐篇处理（第 {n} 次尝试），页面每几秒读一次进度。当前版本在页面上不能停止。本机操作者停掉服务时，服务最多等 10 秒，正在进行的一步（例如一次模型阅读）多半会被打断：这一步的结果可能未知，它的外部额度可能已经用掉，不会自动重发。服务恢复后，页面会显示能不能续跑以及原因。', {n: wsNum(attempt?.number)}),
  button:null, detail:wsBatchDetail(value)};
}
function wsBatchStopped(value) {
 const run = value?.run || {}, stop = run.stop || run.attempt || {};
 const reason = wsStopText(stop);
 if (run.resumable === true) return {kind:'part', label:v1t('已停下，可以续跑'), text:reason + wsGap() + v1t('点「继续」从停下的地方接着跑。'), button:[v1t('继续'), 'advance'], detail:wsBatchDetail(value)};
 const code = run.resume_blocked?.code;
 // The consent check of a resume gives the stage-progression-consent-* codes (wiki_project_progression.py:383-387): same words as above.
 const why = Object.hasOwn(wsResumeBlocked, code) ? wsResumeBlocked[code] : Object.hasOwn(wsConsentBlocks, code) ? wsConsentBlocks[code][1] + v1t('。')
  : v1t('现在不能续跑，原因代码见技术细节。');
 return {kind:'block', label:v1t('已停下'), text:reason + wsGap() + why, button:null, detail:wsBatchDetail(value), raw:JSON.stringify({status:'stopped', stop:run.stop, resume_blocked:run.resume_blocked})};
}
// Seven display states from DESIGN 8.7, plus the six "consent unusable" reasons.
function wsAuto() {
 const prog = wsProg(), p = rt.overview?.project, scoped = p?.intake_report?.necessary_clarification_complete === true;
 const none = {kind:'idle', label:v1t('没带'), text:v1t('这次启动没有带同意书。每一步要你单独授权'), button:null, installed:false};
 if (!prog || prog.state === 'loading') return {kind:'idle', label:v1t('读取中'), text:v1t('正在读取推进状态'), button:null, installed:null};
 if (prog.state === 'absent') return none;
 if (prog.state === 'error') {
  const reason = wsConsentBlocks[prog.code];
  if (reason) return {kind:'block', label:reason[0], text:reason[1], button:null, installed:true, blocked:true};
  // An expired permit is not a missing one (review-601 P3-1): wiki_project_progression_http.py:31 GRANT_BLOCKERS.
  if (prog.code === 'stage1-run-grant-expired')
   return {kind:'block', label:v1t('已过期'), text:wsResumeBlocked['stage1-run-grant-expired'], button:[v1t('去连接与设置'),'settings'], installed:true, blocked:true, raw:prog.code};
  if (prog.code === 'stage-progression-budget-unavailable')
   return {kind:'block', label:v1t('缺运行许可'), text:v1t('同意书有，但这一段的运行许可还没有，所以没有推进'), button:[v1t('去连接与设置'),'settings'], installed:true, blocked:true, raw:prog.code};
  // A refused resume (POST 409) carries the same code as run.resume_blocked (wiki_project_progression.py:434-439).
  if (Object.hasOwn(wsResumeBlocked, prog.code)) return {kind:'block', label:v1t('不能续跑'), text:wsResumeBlocked[prog.code], button:null, installed:true, blocked:true, raw:prog.code};
  return {kind:'err', label:v1t('出错'), text:v1t('读取或推进时出错，没有重复执行'), button:null, installed:true, raw:prog.code};
 }
 if (prog.state === 'held') return {kind:'idle', label:v1t('读取暂停'), text:prog.by === 'write' ? v1t('有一次提交正在保存，推进状态稍后再读') : v1t('有作业在跑，推进状态稍后再读'), button:null, installed:null};
 const status = prog.value.status;
 const out = {installed:true, raw:status};
 // The last answer was running and the reads since failed: the hold stays, and the page says it cannot read the progress now.
 if (status === 'running' && prog.unreadable) return {...out, kind:'err', label:v1t('读不到进度'), text:v1t('读不到进度，后台可能仍在运行。页面保持暂停，稍后自动再读。'), button:null, detail:wsBatchDetail(prog.value), raw:prog.failCode || status};
 if (status === 'running') return {...out, ...wsBatchRunning(prog.value)};
 if (status === 'stopped') return {...out, ...wsBatchStopped(prog.value)};
 if (!scoped || status === 'waiting-for-project-scope') return {...out, kind:'wait', label:v1t('等你确认范围'), text:v1t('范围还没确认，推进不了'), button:[v1t('去确认范围'),'scope']};
 if (status === 'waiting-for-predecessor') return {...out, kind:'idle', label:v1t('等上一段'), text:v1t('上一段还没有交付，这一段先等着'), button:null};
 if (status === 'waiting-for-spending-grant') return {...out, kind:'block', label:v1t('缺运行许可'), text:v1t('同意书有，但这一段的运行许可还没有，所以没有推进'), button:[v1t('去连接与设置'),'settings']};
 if (status === 'in-progress') return {...out, kind:'run', label:v1t('进行中'), text:v1t('正在推进。不需要你操作'), button:null};
 if (status === 'execution-unknown') return {...out, kind:'block', label:v1t('结果未确认'), text:v1t('上一次推进已经发出，结果还没确认。不会再发一次'), button:[v1t('核对上次提交'),'history']};
 if (status === 'saved') return {...out, kind:'done', label:v1t('已保存'), text:v1t('这一段已推进完并保存'), button:null};
 return {...out, kind:'idle', label:v1t('还没开始'), text:v1t('这一段还没有开始推进'), button:[v1t('推进'),'advance']};
}
function wsAutoRow() {
 const a = wsAuto();
 if (a.installed === false) return '';
 const lock = wsLock();
 const button = a.button ? (a.button[1] === 'advance' ? wsBtn(a.button[0], 'data-ws-advance', lock || (wsReadonly() ? v1t('这是历史归档，不能在这里改') : ''))
  : `<button type="button" class="hs-button" data-ws-go="${a.button[1]}">${a.button[0]}</button>`) : '';
 const stage2 = a.kind === 'done' || a.label === v1t('已保存') ?
  `<p class="ws-conn-sub">${v1t('{n} Stage 2 现在还不能自动推进，要你到 Stage 2 页接通', {n: wsTag('idle',v1t('等上一段'))})} <button type="button" class="hs-button" data-ws-go="stage2">${v1t('去 Stage 2')}</button></p>` : '';
 return `<section class="ws-conn" data-ws-auto="${a.kind}" aria-label="${v1t('自动推进')}"><div><strong>${v1t('自动推进')}</strong> ${wsTag(a.kind, a.label)} <span>${esc(a.text)}</span> ${button}</div>${a.detail || ''}${stage2}${a.raw ?`<details class="ws-tech"><summary>${v1t('技术细节：原始状态')}</summary><pre>${esc(a.raw)}</pre></details>` : ''}</section>`;
}

// ---------- quota ----------
function wsBudget() {
 const b = rt.overview?.project?.settings?.budgets || rt.meta?.run_limits || null;
 const used = rt.overview?.models?.calls_reserved;
 return {b, used};
}
function wsQuota(inCard = false) {
 const auto = wsAuto(), {b, used} = wsBudget();
 // Inside an authorization card the bar shows this step's own limit, never a pointer back to the card (review P2-7).
 if (inCard && !(b && Number(b.model_calls) > 0)) return `<div class="ws-quota ws-quota-gray"><b>${v1t('这一步的上限')}</b><span>${v1t('还没有这一段的运行许可，服务没有给出这一步的上限和有效期')}</span></div>`;
 if (auto.installed !== true && !(b && Number(b.model_calls) > 0)) {
  return `<div class="ws-quota ws-quota-gray"><b>${v1t('额度')}</b><span>${v1t('每一步的上限写在那一步的授权卡里')}</span></div>`;
 }
 if (!b) return `<div class="ws-quota ws-quota-gray"><b>${v1t('额度')}</b><span>${v1t('还没有这一段的运行许可')}</span></div>`;
 const num = value => Number.isFinite(Number(value)) ? `<code>${esc(value)}</code>` : `<code>${v1t('未提供')}</code>`;
 const usedPart = Number.isSafeInteger(used) ? `${v1t('已预留 {n} /', {n: num(used)})} ` : '';
 return `<div class="ws-quota"><b>${v1t('额度')}</b><span>${v1t('模型调用 {usedPart}上限 {n} · 检索 上限 {n2} · 总共最多 {n3} 秒', {usedPart, n: num(b.model_calls), n2: num(b.search_calls), n3: num(b.seconds)})}</span><em class="ws-ntag">${v1t('工程记录')}</em><small>${v1t('有效期以服务读到的运行许可为准，页面没有读到到期时间')}</small></div>`;
}

// ---------- scope page (8.6) ----------
function wsScopeConfirmed() { return rt.overview?.project?.intake_report?.necessary_clarification_complete === true; }
const wsIntOk = value => /^[1-9][0-9]*$/.test(String(value).trim());
function wsScopeMissing(values) {
 const missing = [], bytes = new TextEncoder().encode(values.note || '').length;
 if (!values.geography) missing.push(v1t('地域范围'));
 if (values.geography === 'specified' && !String(values.geographyValue).trim()) missing.push(v1t('地区'));
 if (!wsIntOk(values.target)) missing.push(v1t('正式文献目标'));
 if (!wsIntOk(values.priority)) missing.push(v1t('优先阅读目标'));
 if (!String(values.note || '').trim()) missing.push(v1t('范围说明'));
 else if (bytes > 4096) missing.push(v1t('范围说明（超过 4096 字节）'));
 return missing.length ? v1t('还缺：{items}', {items: missing.join(v1t('、'))}) : '';
}
function wsScopeGate(app) {
 return wsScopeMissing(liveScopeValues()) || (wsReadonly() ? v1t('这是历史归档，不能在这里改') : wsLock());
}
// Re-evaluates the confirm buttons without repainting, so typing keeps focus.
function wsPatchScopeButtons(app) {
 const gate = wsScopeGate(app);
 for (const button of app.el.querySelectorAll('[data-ws-confirm]')) {
  const reason = gate || (button.hasAttribute('data-ws-needs-check') && !app.wikiS1?.wsConsentOk ? v1t('请先勾选确认') : '');
  button.disabled = !!reason || button.dataset.v1Gated === '1';
  const why = button.parentElement.querySelector('.ws-why');
  if (why) { why.textContent = reason; why.hidden = !reason; }
 }
}
function wsScopePage(app) {
 const p = rt.overview?.project, values = liveScopeValues();
 const lock = wsLock(), readonly = wsReadonly();
 const disabled = lock || readonly ? 'disabled' : '';
 const choices = [['', v1t('请明确选择')], ['specified', v1t('指定地区')], ['unrestricted', v1t('不限制')], ['not-applicable', v1t('不适用')]];
 const intOk = wsIntOk;
 const bytes = new TextEncoder().encode(values.note || '').length;
 const missingReason = wsScopeMissing(values);
 const err = (ok, value) => ok || value === '' ? '' : `<small class="ws-field-err">${v1t('请填 1 以上的整数')}</small>`;
 const checked = app.wikiS1?.wsConsentOk === true;
 const auto = wsAuto();
 // The service has no draft store for the scope; the form text is only kept in this page.
 const draftWhy = v1t('后台还没有「范围草稿」，现在填的内容只留在这个页面里，刷新会丢');
 const gate = missingReason || (readonly ? v1t('这是历史归档，不能在这里改') : lock);
 const form = `<section class="wiki-s1-card ws-scope" data-ws-scope-form><div class="ws-head"><h2>${v1t('研究范围')}</h2><small>${v1t('保存后生成「范围 v{n}」。以后修改会生成新版本，旧版本保留。', {n: esc(p?.input_version ?? 1)})}</small></div>
 <div class="ws-grid">
  <label>${v1t('研究主题')}<input value="${esc(p?.brief?.original_description || '')}" readonly></label>
  <label>${v1t('地域范围')}<select data-live-geography ${disabled}>${choices.map(([v,l]) => `<option value="${v}" ${values.geography===v?'selected':''}>${l}</option>`).join('')}</select></label>
  ${values.geography === 'specified' ? `<label>${v1t('地区')}<input data-live-geography-value maxlength="240" value="${esc(values.geographyValue)}" ${disabled} placeholder="${v1t('选择指定地区时填写')}"></label>` : ''}
  <label>${v1t('正式文献目标')}<input data-live-target type="number" min="1" value="${esc(values.target)}" ${disabled}><small>${v1t('最后要纳入的篇数上限')}</small>${err(intOk(values.target), values.target)}</label>
  <label>${v1t('优先阅读目标')}<input data-live-priority type="number" min="1" value="${esc(values.priority)}" ${disabled}><small>${v1t('先精读的篇数')}</small>${err(intOk(values.priority), values.priority)}</label>
  <label class="ws-wide">${v1t('范围说明')}<textarea data-live-scope rows="3" ${disabled}>${esc(values.note)}</textarea>${bytes > 4096 ? `<small class="ws-field-err">${v1t('超过 4096 字节')}</small>` : `<small>${v1t('必填，最多 4096 字节')}</small>`}</label>
 </div></section>`;
 let card;
 if (readonly) card = `<section class="decide ws-decide">${wsArchiveNote()}</section>`;
 else if (auto.installed === true && !auto.blocked) {
  // 4a: a consent file was supplied at startup. Its contents are not readable from the page yet.
  const rows = [[v1t('有没有'), v1t('有'), v1t('这次启动带了同意书；页面读不到它的内容，核对由服务做')],
   [v1t('覆盖 Stage 1'), v1t('还没有'), v1t('后台没有给出同意书内容的只读接口，页面不能显示它是否覆盖这一段')],
   [v1t('覆盖 Stage 2、Stage 3'), v1t('没覆盖'), v1t('到那一段时要你单独接通')],
   [v1t('有效到'), v1t('还没有'), v1t('后台没有给出到期时间的只读接口')],
   [v1t('这一段的运行许可'), wsBudget().b && Number(wsBudget().b.model_calls) > 0 ? v1t('有') : v1t('没有'), v1t('有同意书还不够，推进前还要有这一段的运行许可')]];
  card = `<section class="decide ws-decide" data-ws-consent="provided"><span class="ws-label">${v1t('你要点的第 1 处')}</span><h2>${v1t('确认范围，并按这次启动带来的同意书开始')}</h2>
  <p>${v1t('同意书是启动 Wiki 时带进来的，页面不能改它，只能照它推进。到上限或过了有效期就停。')}</p>
  <table class="ws-limits"><thead><tr><th>${v1t('这份同意书')}</th><th>${v1t('现在怎样')}</th><th>${v1t('说明')}</th></tr></thead><tbody>${rows.map(r => `<tr><th scope="row">${r[0]}</th><td>${r[1]}</td><td>${r[2]}</td></tr>`).join('')}</tbody></table>
  ${wsQuota()}
  <label class="ws-check"><input type="checkbox" data-ws-consent-check ${checked ? 'checked' : ''}> ${v1t('我确认上面的范围，并同意按这份同意书自动推进 Stage 1。选方向和对评审的决定仍然由我本人做。')}</label>
  <div class="ws-actions">${wsBtn(v1t('确认范围并开始自动推进'), 'data-ws-confirm="advance" data-ws-needs-check', gate || (checked ? '' : v1t('请先勾选确认')), 'hs-button-primary')}${wsBtn(v1t('只保存范围草稿'), 'data-ws-draft', draftWhy)}</div></section>`;
 } else {
  const blockedLine = auto.blocked ? `<p class="ws-blocked">${v1t('{n} 同意书用不了：{n2}。下面改按逐步授权走。', {n: wsTag('block',v1t('被拦下')), n2: esc(auto.text)})}</p>` : '';
  card = `<section class="decide ws-decide" data-ws-consent="${auto.blocked ? 'unusable' : 'absent'}"><span class="ws-label">${v1t('你要点的第 1 处')}</span><h2>${v1t('保存并确认范围')}</h2>
  ${blockedLine}<p>${v1t('这次启动没有提供整轮同意书，所以后面每一步开始前都会单独请你授权。')}</p>
  <ol class="ws-preview"><li><b>${v1t('现在：')}</b>${v1t('只保存范围，不检索、不调用模型')}</li><li><b>${v1t('接着：')}</b>${v1t('到「运行与操作」授权一次检索规划，再授权执行查询')}</li><li><b>${v1t('之后：')}</b>${v1t('来源获取、阅读各自授权')}</li></ol>
  <div class="ws-actions">${wsBtn(v1t('保存并确认范围'), 'data-ws-confirm="save"', gate, 'hs-button-primary')}${wsBtn(v1t('只保存范围草稿'), 'data-ws-draft', draftWhy)}</div></section>`;
 }
 const note = rt.error ? `<div class="live-error ws-err" role="alert">${v1t('{n} 没有保存：{n2}，表单内容保留。', {n: wsTag('err',v1t('出错')), n2: esc(rt.error)})}</div>` : '';
 const busy = rt.busy ? `<p class="ws-run" role="status">${v1t('{n} 正在保存范围', {n: wsTag('run',v1t('进行中'))})}</p>` : '';
 return `<section data-v1-card data-wiki-ops="scope" aria-label="${v1t('确认范围')}">${note}${busy}${form}${card}</section>`;
}

// ---------- run tab: seven-row process table (8.7) ----------
function wsPhaseRows() {
 const phases = rt.overview?.stage1?.progress?.phases;
 const kinds = {recorded:'done', partial:'part', available:'wait', required:'wait', held:'block', running:'run',
  pending:'idle', unconnected:'idle', unknown:'block'};
 const rows = []; let before = true;
 for (const id of Object.keys(wsPhaseNames)) {
  const found = phases?.find(row => row.phase_id === id);
  let kind = found ? kinds[found.status] || 'idle' : 'idle';
  let label = '';
  if (kind === 'wait' && !before) { kind = 'idle'; label = v1t('未开始'); }
  if (kind === 'wait' && id === 'scope') label = v1t('等你');
  // No query service in this launch (project_host.stage1_view: query_execution is null): the progress row says 「unconnected」, or
  // 「unknown」 when a ledger exists but holds no query count (project_stage1_progress.py: unknown is tested before unconnected).
  // Either way nothing is blocked and nothing is unknown about the service: it is not connected, as the three query buttons say.
  const noQueryService = id === 'query' && !rt.overview?.stage1?.query_execution && ['unknown', 'unconnected'].includes(found?.status);
  if (noQueryService) { kind = 'idle'; label = v1t('还没接通'); }
  if (id === 'planning' && wsPlanFailure()) { kind = 'err'; label = wsPlanFailure().status === 'validation-failed' ? v1t('没过校验') : v1t('结果没法确认'); }
  rows.push({id, name:wsPhaseNames[id], kind, label, raw:found || null,
   // Status 「unconnected」 means this launch has no query service (project_host.stage1_view: query_execution is null);
   // the default reason the host attaches then is the permission one, which is not the cause. Say what the buttons say.
   reason:noQueryService ? v1t('查询执行还没接通') : wsReasons[found?.reason] || (found?.reason ? '' : v1t('还没有读到这一步的状态'))});
  before = before && kind === 'done';
 }
 return rows;
}
function wsScopeSummary() {
 const p = rt.overview?.project, scope = p?.intake_report?.scope;
 if (!wsScopeConfirmed()) return v1t('还没有确认范围');
 const geo = scope?.geography, names = {unrestricted:v1t('不限制'), 'not-applicable':v1t('不适用')};
 const geoText = geo?.status === 'specified' ? v1t('指定地区：{value}', {value: geo.value ?? v1t('未提供')}) : names[geo?.status] || v1t('未提供');
 const target = p.intake_report.formal_final_count?.target, priority = scope?.priority_reading_target?.value;
 return `${v1t('范围 v{input_version} · {geoText} · 文献目标 {n} · 优先阅读 {n2}', {input_version: p.input_version, geoText, n: target ?? v1t('未提供'), n2: priority ?? v1t('未提供')})}`;
}
function wsHasConsent() { return wsAuto().installed === true && !wsAuto().blocked; }
function wsLibraryCounts() {
 const library = rt.library;
 if (!library?.rows) return null;
 const count = key => library.rows.filter(row => row.screening_status === key).length;
 return {include:count('include'), exclude:count('exclude'), pending:count('pending'), loaded:library.rows.length, total:library.total};
}
function wsSavedPlan() {
 return (rt.modelHistory?.actions || []).some(a => (a.result || a).operation === 'plan-search' && (a.result || a).output_ref);
}
// ---------- an action that has no result yet (gaps 6 and 16): say so, never 「还没有查询 / 还没有候选」 ----------
// Status codes from the service (research_workspace_native): project_stage1_progress.py ACTIVE and UNCERTAIN, project_stage1.py
// stage1_status "query-action-<status>" (set while the owned query writer has a row that is not completed, and then the
// overview carries no ledger), progress.next_action.reason active-action / uncertain-action, project_stage1_source_service.py
// UNSETTLED, jobs with error.code project-query-bootstrap-expired (project_stage1_queries.py:425-428, no recovery route).
const WS_ACTIVE = ['intent-recorded', 'queued', 'running', 'dispatching'];
const WS_UNCERTAIN = ['dispatch-unobserved', 'execution-unknown', 'failed-or-unknown'];
const WS_SOURCE_UNSETTLED = ['intent-recorded', 'queued', 'dispatching', 'execution-unknown'];
function wsRowsOf(value) { return Array.isArray(value) ? value : value && typeof value === 'object' ? Object.values(value) : []; }
function wsSince(row) {
 for (const key of ['recorded_at', 'started_at', 'created_at', 'dispatched_at', 'updated_at', 'at']) if (row && row[key] != null && row[key] !== '') return row[key];
 return null;
}
// Gap 1 (front end): when does the authorization end, and is what is left enough for one call?
// Fields the service gives: query_execution.expires_at_unix (seconds) and, for model operations, the offer's expires_at (ISO) with max_seconds.
// Nothing is shown when the field is absent; WS_CALL_SECONDS is the page's estimate of one model call.
const WS_CALL_SECONDS = 300;
function wsExpiryLine(at) {
 const ms = typeof at === 'number' ? at * 1000 : Date.parse(at);
 if (!Number.isFinite(ms)) return '';
 const left = Math.floor((ms - Date.now()) / 1000), time = typeof wsgFmtTime === 'function' ? wsgFmtTime(ms / 1000) : new Date(ms).toISOString();
 if (left <= 0) return `<p class="ws-expiry ws-expiry-low" data-ws-expiry="expired" role="alert">${wsTag('err', v1t('已过期'))} ${esc(v1t('授权已经过期（{time}），要重新授权才能继续。', {time}))}</p>`;
 const duration = typeof wsgDuration === 'function' ? wsgDuration(left) : left + 's';
 const low = left < WS_CALL_SECONDS;
 return `<p class="ws-expiry${low ? ' ws-expiry-low' : ''}" data-ws-expiry="${low ? 'low' : 'ok'}" role="${low ? 'alert' : 'note'}">${esc(v1t('授权到期：{time}，还剩 {left}', {time, left: duration}))}${low ? ` ${wsTag('block', v1t('时间可能不够'))} ${esc(v1t('剩余时间可能不够一次调用跑完（少于 5 分钟）：跑到一半过期，这次调用会作废。建议重新授权后立刻运行。'))}` : ''}</p>`;
}
function wsModelExpiry(operation) {
 const offer = realModelOffers().find(o => o.operation === operation && o.expires_at);
 return offer ? wsExpiryLine(offer.expires_at) : '';
}
// every in-flight row the overview carries (wsInflight picks the one to show; the refresh timer and the wait after a write ask for all of them)
function wsInflightRows() {
 const s = rt.overview?.stage1;
 if (!s || typeof s !== 'object') return [];
 const found = [];
 const add = (kind, step, status, code, since) => found.push({kind, step, status, code, since: since ?? null});
 const status = String(s.stage1_status ?? '');
 if (status.startsWith('query-action-')) add(WS_UNCERTAIN.includes(status.slice(13)) ? 'uncertain' : 'active', 'query', status.slice(13), 'stage1_status=' + status);
 const library = String(s.screening_library?.status ?? '');
 if (library.startsWith('query-action-')) add(WS_UNCERTAIN.includes(library.slice(13)) ? 'uncertain' : 'active', 'query', library.slice(13), 'screening_library.status=' + library);
 if (status === 'owner-reopen-required') add('owner', 'query', 'owner-reopen-required', 'stage1_status=owner-reopen-required');
 const q = s.query_execution || {};
 if (WS_UNCERTAIN.includes(q.status) || WS_ACTIVE.includes(q.status)) add(WS_UNCERTAIN.includes(q.status) ? 'uncertain' : 'active', 'query', q.status, 'query_execution.status=' + q.status);
 for (const job of [...wsRowsOf(q.jobs), ...wsRowsOf(q.query_history?.history)]) {
  const code = job?.error?.code ?? job?.failure?.code;
  if (job?.status === 'execution-unknown' && code === 'project-query-bootstrap-expired') add('bootstrap-expired', 'query', job.status, 'query_execution.jobs[].error.code=' + code, wsSince(job));
  else if (WS_UNCERTAIN.includes(job?.status)) add('uncertain', 'query', job.status, 'query job status=' + job.status, wsSince(job));
  else if (WS_ACTIVE.includes(job?.status)) add('active', 'query', job.status, 'query job status=' + job.status, wsSince(job));
 }
 // the parse after a fetch (followup.status, project_source_saved_pipeline.py): in flight until it is registered or fails
 for (const job of wsRowsOf(s.source_execution?.jobs)) if (['processing-intent', 'parser-observation-saved'].includes(job?.followup?.status)) add('active', 'reading', job.followup.status, 'source job followup.status=' + job.followup.status, wsSince(job.followup));
 for (const job of wsRowsOf(s.source_execution?.jobs)) if (WS_SOURCE_UNSETTLED.includes(job?.status)) add(job.status === 'execution-unknown' ? 'uncertain' : 'active', 'reading', job.status, 'source job status=' + job.status, wsSince(job));
 // active_jobs rows carry only key, status, input_version, brief_sha256 (project_model.py:1149-1156); the operation is in the models.jobs row of the same key
 const modelRows = new Map(wsRowsOf(rt.overview?.models?.jobs).filter(row => row && typeof row === 'object').map(row => [row.key, row]));
 for (const job of wsRowsOf(rt.overview?.models?.active_jobs)) if (job && typeof job === 'object') { const operation = job.operation ?? modelRows.get(job.key)?.operation; add('active', operation === 'plan-search' ? 'planning' : 'reading', String(job.status ?? 'running'), 'models.active_jobs', wsSince(modelRows.get(job.key) ?? job)); }
 const next = s.progress?.next_action;
 if (next?.reason === 'active-action' || next?.reason === 'uncertain-action') add(next.reason === 'active-action' ? 'active' : 'uncertain', ['reading', 'planning'].includes(next.phase_id) ? next.phase_id : 'query', next.reason, 'progress.next_action.reason=' + next.reason);
 return found;
}
function wsInflight() {
 const found = wsInflightRows();
 if (!found.length) return null;
 const rank = ['bootstrap-expired', 'uncertain', 'owner', 'active'];
 found.sort((a, b) => rank.indexOf(a.kind) - rank.indexOf(b.kind));
 const top = found[0];
 // a start time, when any row carries one; else the saved history of the page's own click
 let since = found.map(row => row.since).find(Boolean);
 if (!since) since = wsSince((rt.history?.actions || []).filter(row => /^stage1-(query|sources)/.test(row.kind || '') && ['intent-recorded', 'execution-unknown'].includes(row.status)).at(-1));
 return {kind: top.kind, step: top.step, status: top.status, since, codes: [...new Set(found.map(row => row.code))]};
}
// A query the worker refused AFTER the click was handed over (history row outcome "refused-known-unsent", error.code from the gate in
// planned_queries.py, e.g. query-ledger-capacity-exhausted): nothing was sent. The newest such row is shown on the query step.
function wsQueryRefusedNote() {
 const q = rt.overview?.stage1?.query_execution;
 // Only when the newest row is the refusal: a query that succeeded after it makes the older refusal history, not news.
 const row = wsRowsOf(q?.query_history?.history).at(-1);
 if (row?.outcome !== 'refused-known-unsent') return '';
 const code = String(row.error?.code ?? '');
 const [reason, next] = wsActReasonFor(code) || [v1t('这次检索没有发出：服务在发出之前就拒绝了，没有向检索来源发出请求。'), v1t('看技术细节里的原因码，处理后再点一次。')];
 return `<div class="live-error ws-err" role="alert" data-ws-query-refused>${wsTag('block', v1t('没有发出'))} ${esc(reason)}${next ? ' ' + esc(v1t('下一步：{next}', {next})) : ''}<details class="ws-tech"><summary>${v1t('技术细节')}</summary><code>${esc(code)}</code></details></div>`;
}
function wsInflightNote() {
 const f = wsInflight();
 if (!f) return '';
 const step = f.step === 'reading' ? v1t('来源获取或阅读') : f.step === 'planning' ? v1t('检索规划') : v1t('检索查询');
 const when = f.since ? v1t('从 {time} 开始', {time: typeof wsgFmtTime === 'function' ? wsgFmtTime(f.since) : String(f.since)}) : v1t('服务没有给出开始时间');
 const can = {
  active: (typeof realLongPauseNote === 'function' && realLongPauseNote()) ? v1t('作业进行中，为避免干扰暂停自动刷新，预计 {n} 秒后查看结果{est}。想现在看，点「刷新进度」。', {n: realLongPauseNote().seconds, est: realLongPauseNote().estimated ? v1t('（页面估计，服务没有给出作业上限）') : ''}) : (typeof realEverySeconds === 'function' && realEverySeconds()) ? v1t('现在可以做：等着，页面每 {n} 秒自动刷新一次（这类作业读得太勤会拖慢后台）；也可以点「刷新进度」。', {n: realEverySeconds()}) : v1t('现在可以做：等着，页面在有动作进行时每 10 秒自动刷新；也可以点「刷新进度」。'),
  uncertain: v1t('现在可以做：点「刷新进度」。结果没法确认，不会自动重发；仍不行就要恢复所有权（有恢复提议时会出现在「查询与来源」里）或后台处理。'),
  owner: typeof realQueryOwnerOffer === 'function' && realQueryOwnerOffer() ? v1t('现在可以做：到「运行与操作」的「查询与来源」展开「恢复账本所有权」，勾选确认后点「恢复已保存运行」。') : v1t('现在可以做：这个课题需要恢复所有权，但服务没有给出恢复提议（owner_offer），需要后台处理。'),
  'bootstrap-expired': v1t('这一步的结果没法确认，后台目前没有恢复办法，需要重开课题或等后台修复。')}[f.kind];
 const title = f.kind === 'owner' ? v1t('这个课题需要恢复所有权，页面现在读不到检索记录') : v1t('有一条动作还没有结果：{step}（状态：{status}）', {step, status: f.status});
 return `<section class="wiki-s1-card ws-inflight" data-ws-inflight="${f.kind}" role="status">${wsTag(f.kind === 'active' ? 'run' : 'block')} <b>${esc(title)}</b>
 <p>${esc(when)}${v1Stop()}${esc(v1t('候选和查询记录要等这条动作有结果才会出现；这不是「没有查询」。'))}</p>
 <p>${esc(can)}</p>
 <div class="ws-actions">${wsRefreshBtn()}</div>
 <details class="ws-tech"><summary>${v1t('技术细节')}</summary><code>${f.codes.map(esc).join('<br>')}</code></details></section>`;
}
function wsInflightLine() { return wsInflight() ? v1t('有一条动作还没有结果，候选和查询记录暂时读不到') : ''; }
// ---------- the plan job: saved means validated (gaps 17 and 18) ----------
const WS_PLAN_FAILED = ['validation-failed', 'failed', 'failed-or-unknown', 'execution-unknown'];
function wsPlanJob() {
 const rows = [...(rt.modelHistory?.actions || []).map(a => a.result || a), ...(rt.overview?.models?.jobs || [])].filter(j => j && j.operation === 'plan-search');
 return rows.at(-1) || null;
}
function wsPlanFailure() {
 const job = wsPlanJob();
 return job && WS_PLAN_FAILED.includes(job.status) ? job : null;
}
function wsPlanFailureBox() {
 const job = wsPlanFailure();
 if (!job) return '';
 const unknown = job.status !== 'validation-failed';
 return `<div class="live-error ws-err" role="alert" data-ws-plan-failed="${esc(job.status)}">${wsTag('err', unknown ? v1t('规划结果没法确认') : v1t('规划没过校验'))}
 <p>${unknown ? v1t('这次规划调用没有留下可确认的结果，不会自动重发。') : v1t('模型写出的规划没有通过校验，所以它不是可用的规划；下面保存的是它的原文。')}</p>
 <p>${v1t('下一步：{next}', {next: unknown ? v1t('到操作历史核对这次调用，再决定是否重新授权。') : v1t('点「审阅已保存规划」，改好后「校验并保存修订」；改不好就重开课题。')})}</p>
 ${job.failure ? `<details class="ws-tech" open><summary>${v1t('技术细节：服务给的原文')}</summary><code>${esc(job.failure)}</code></details>` : ''}</div>`;
}
function wsSummary(row) {
 const s = rt.overview?.stage1, queries = Array.isArray(s?.queries) ? s.queries : [];
 if (row.id === 'scope') return wsScopeSummary();
 if (row.id === 'planning') return wsPlanFailure() ? (wsPlanFailure().status === 'validation-failed' ? v1t('规划没过校验') : v1t('规划结果没法确认')) : wsSavedPlan() ? v1t('规划已保存') : row.reason || v1t('还没有检索规划');
 if (row.id === 'query' && !queries.length && wsInflightLine()) return wsInflightLine();
 if (row.id === 'query') return queries.length ? `${v1t('已记录 {length} 条查询意图', {length: queries.length})}` : row.reason || v1t('还没有查询');
 if (row.id === 'screening') {
  const c = wsLibraryCounts();
  if (!c && wsInflightLine()) return wsInflightLine();
  return c ? `${v1t('纳入 {include} · 排除 {exclude} · 待定 {pending}{n}', {include: c.include, exclude: c.exclude, pending: c.pending, n: c.loaded < c.total ? `${v1t('（已读取 {loaded} / {total} 条）', {loaded: c.loaded, total: c.total})}` : ''})}` : row.reason || v1t('还没有可筛选的检索结果');
 }
 if (row.id === 'reading') {
  const r = s?.reading_registration;
  return r?.status === 'ready' ? v1t('阅读登记已完整') : r?.missing_works?.length ? `${v1t('缺 {length} 篇文献的阅读登记', {length: r.missing_works.length})}` : row.reason || v1t('阅读还没完成');
 }
 if (row.id === 'coverage') return s?.coverage_actions?.blockers?.length ? `${v1t('现在卡着 {length} 件事', {length: s.coverage_actions.blockers.length})}` : row.reason || v1t('暂时没有阻塞记录');
 return s?.delivery?.canonical_package ? v1t('交付已保存，等待审阅') : row.reason || v1t('还没有生成交付');
}
function wsQueryTable() {
 const queries = rt.overview?.stage1?.queries;
 if ((!Array.isArray(queries) || !queries.length) && wsInflight()) return wsInflightNote();
 if (!Array.isArray(queries) || !queries.length) return `<p class="wiki-s1-muted">${v1t('这里还没有查询。有了检索规划、你再授权执行以后才会出现。')}</p>`;
 const names = {'intent-recorded-not-executed':v1t('已记录，还没执行'), 'not-executed':v1t('还没执行')};
 return `<div class="ws-scroll"><table class="ws-table"><thead><tr><th scope="col">${v1t('检索词')}</th><th scope="col">${v1t('用途')}</th><th scope="col">${v1t('状态')}</th><th scope="col">${v1t('返回条数')}</th></tr></thead><tbody>${queries.map(q => `<tr><td>${esc(q.query ?? v1t('未提供'))}</td><td>${esc(q.purpose ?? v1t('未提供'))}</td><td>${esc(names[q.status] || q.status || v1t('未提供'))}</td><td>${v1t('未提供')}</td></tr>`).join('')}</tbody></table></div><p class="wiki-s1-muted">${v1t('每个检索渠道的返回条数、去重后条数和是否截断，后台还没有按查询给出，所以先写「未提供」。')}</p>`;
}
function wsPlanDetail(consent) {
 const p = rt.overview.project, offers = realModelOffers(), offer = offers.find(o => o.available && o.operation === 'plan-search');
 const planning = realPlanningState(), lock = wsLock();
 const remaining = Math.max(0, (p.settings?.budgets?.model_calls || 0) - (rt.overview.models?.calls_reserved || 0));
 const scoped = wsScopeConfirmed(), ro = wsReadonly();
 const blockedModel = !planning.allowed ? v1t('模型任务还有未确认的结果。检查原任务，不重发；原记录和已预留的额度保留') : '';
 const common = ro ? v1t('这是历史归档，不能在这里改') : lock;
 const authorizeWhy = common || (!scoped ? v1t('还没有确认范围') : blockedModel || (!remaining ? v1t('没有可用的额度') : '') || (wsLockedChecks('plan') ? '' : v1t('请先勾选确认')));
 const planWhy = common || (!scoped ? v1t('还没有确认范围') : blockedModel || (offer ? '' : v1t('没有本课题的运行许可，见连接与设置')));
 const reviewable = wsSavedPlan();
 const stepwise = !consent;
 return `${realPlanningFailure()}${wsPlanFailureBox()}
 ${stepwise && !ro ? `<section class="ws-grant" data-ws-grant="plan"><span class="ws-label">${v1t('授权：检索规划')}</span><p><b>${v1t('会做：')}</b>${v1t('让 Codex 规划查询。')}<b>${v1t('不会做：')}</b>${v1t('不检索、不读来源。')}</p>${wsQuota(true)}${wsModelExpiry('plan-search')}<p class="wiki-s1-muted" data-wsg-no-reason>${v1t('授权理由：现在的授权接口没有理由这一项，页面不收集。')}</p>
 <label class="ws-check"><input type="checkbox" data-ws-check="plan" ${wsLockedChecks('plan') ? 'checked' : ''}> ${v1t('我确认只授权这一次、这一件事')}</label>
 <div class="ws-actions">${wsBtn(v1t('授权一次检索规划'), 'data-real-action="authorize-plan" data-ws-gate="plan"', authorizeWhy)}${wsBtn(v1t('运行 Codex 检索规划'), 'data-real-action="plan"', planWhy, 'hs-button-primary')}</div></section>` : ''}
 <div class="ws-actions">${reviewable ? wsBtn(v1t('审阅已保存规划'), 'data-real-action="review-plan"', common) : ''}</div>
 <h4>${v1t('已保存的检索规划')}</h4>${wsPlanTable()}
 ${ro ? '' : `<details class="ws-adv" ${realPlanDraftCurrent() || rt.wsAdvOpen ? 'open' : ''} data-ws-adv><summary>${v1t('高级')}</summary><p class="wiki-s1-muted">${v1t('这是审阅导入，不是新模型输出；原模型输出保持保存。')}</p>${rt.overview.project.intake_report?.necessary_clarification_complete === true && rt.overview.project.plan === null ? wsBtn(v1t('导入已有规划（不调用模型）'), 'data-real-action="import-plan"', common || (realPlanImportReady() ? '' : v1t('现在还不能导入：要先有确认过的范围，且没有进行中的任务'))) : `<p class="wiki-s1-muted">${v1t('现在还不能导入：这个课题已经有规划，或范围还没确认。')}</p>`}${wsPlanDraft()}</details>`}`;
}
function wsLockedChecks(id) { return apps[0]?.wikiS1?.wsChecks?.[id] === true; }
function wsPlanTable() {
 const queries = rt.overview?.stage1?.queries;
 if (!wsSavedPlan() && !(Array.isArray(queries) && queries.length)) return `<p class="wiki-s1-muted">${v1t('这里还没有检索规划。授权并运行以后，每条查询会列在这里。')}</p>`;
 return `<p class="wiki-s1-muted">${v1t('{n}（原模型输出在「审阅已保存规划」里，修订不覆盖原文）', {n: wsPlanFailure() ? v1t('没通过校验的模型原文，不是可用的规划') : wsSavedPlan() ? v1t('Codex 本次生成') : v1t('后台记录的查询意图')})}</p>${wsQueryTable()}`;
}
function wsPlanDraft() {
 // The existing renderer owns the draft editor; show it inside the advanced fold when active.
 if (!realPlanDraftCurrent()) return '';
 const d = rt.planDraft;
 return `<div class="ws-draft"><label>${v1t('规划原文')}<textarea data-real-plan rows="8" maxlength="65536">${esc(d.text || '')}</textarea></label>${wsBtn(v1t('校验并保存修订'), 'data-real-action="compile-plan"', wsLock())}<p class="wiki-s1-muted" data-ws-note-unsupported>${v1t('后台暂不保存修订说明（需要后台）：这个表单不能附带说明，请把修订原因记在别处。')}</p></div>`;
}
// Resume the saved ledger owner after a Host restart (gap 8). The service offers it in query_execution.owner_offer (offer_ref, offer_sha256)
// only when the status is owner-reopen-required; the request is the one the Host's own page sends (projects.js queryAction):
// POST stage1/query-restore-owner {revision, input_version, brief_sha256, offer_ref, offer_sha256, confirmed:true}.
// Not in the design draft: kept as small as it can be, folded, and only after a tick.
function wsOwnerBlock(common) {
 const state = apps[0]?.wikiS1 || {}, ok = state.wsOwnerOk === true && state.wsOwnerRef === rt.ref;
 return `<details class="ws-owner" data-ws-owner ${state.wsOwnerOpen || wsActShown(['real-action=query-restore-owner']) ? 'open' : ''}><summary><b>${v1t('恢复账本所有权（服务重启后需要）')}</b></summary>
 <p class="wiki-s1-muted">${v1t('只恢复控制权和历史，不执行查询、不调用模型；下一步仍要你单独操作。')}</p>
 <p class="wiki-s1-muted">${v1t('账本太大时后台目前恢复不了（input-file-bound），那时需要后台修复。')}</p>
 <label class="ws-check"><input type="checkbox" data-ws-owner-check ${ok ? 'checked' : ''}> ${v1t('我确认：只恢复这个课题已保存账本的所有权，不重发任何检索')}</label>
 <div class="ws-actions">${wsBtn(v1t('恢复已保存运行'), 'data-real-action="query-restore-owner"', common || (ok ? '' : v1t('请先勾选确认')))}</div></details>`;
}
function wsQueryDetail(consent) {
 const s = rt.overview.stage1, q = s.query_execution, lock = wsLock(), ro = wsReadonly();
 const common = ro ? v1t('这是历史归档，不能在这里改') : lock;
 const step = (key, label, prerequisite) => wsBtn(label, `data-real-action="${key}"`, common || (q?.[prerequisite] ? '' : v1t('现在还不能做这一步：{why}', {why: q ? v1t('服务当时没有给出这个操作') : v1t('查询执行还没接通')})));
 const owner = realQueryOwnerOffer();
 const stepwise = consent ? '' : `<section class="ws-grant" data-ws-grant="query"><span class="ws-label">${v1t('授权：查询')}</span><p><b>${v1t('会做：')}</b>${v1t('按已保存的规划执行查询。')}<b>${v1t('不会做：')}</b>${v1t('不调用模型、不读论文全文。')}</p>${wsQuota()}${q?.expires_at_unix != null ? wsExpiryLine(q.expires_at_unix) : ''}</section>`;
 return `${stepwise}<div class="ws-actions">${consent ? '' : step('query-authorize', v1t('授权已保存查询'), 'authorization_offer')}${consent ? '' : step('query-bootstrap', v1t('准备查询运行'), 'bootstrap_offer')}${consent ? '' : step('query-execute', v1t('执行当前查询'), 'query_offer')}${wsRefreshBtn()}</div>
 ${owner ? wsOwnerBlock(common) : ''}
 ${consent ? `<p class="wiki-s1-muted">${v1t('这一轮由同意书自动往下走，这里只有查看和刷新。')}</p>` : ''}
 ${wsQueryRefusedNote()}
 <h4>${v1t('查询')}</h4>${wsQueryTable()}<p class="wiki-s1-muted">${v1t('下一个来源仍要用当前服务给出的操作，不会自动提交。')}</p>`;
}
function wsScreeningDetail() {
 const c = wsLibraryCounts();
 if (!c && wsInflight()) return wsInflightNote();
 return `<p>${c ? `${v1t('纳入 {include} · 排除 {exclude} · 待定 {pending}', {include: c.include, exclude: c.exclude, pending: c.pending})}` : v1t('还没有可筛选的检索结果。')}</p><button type="button" class="hs-button" data-s1-tab="sources">${v1t('去筛选')}</button>
 <p class="wiki-s1-muted">${v1t('筛选决定要到「来源与图谱」里逐篇做；这里只汇总。')}</p>`;
}
function wsReadingDetail() {
 const s = rt.overview.stage1, r = s.reading_registration, lock = wsLock(), ro = wsReadonly();
 const ready = !!(s.ledger && s.checkpoint?.current === true && s.saved_records_connected === true && r?.status === 'ready' && r.grants_execution === false && r.missing_works?.length === 0 && realCurrent(r));
 const common = ro ? v1t('这是历史归档，不能在这里改') : lock;
 return `<p>${v1t('阅读登记：{n} · 缺少登记的文献 {n2} 篇', {n: esc(r?.status === 'ready' ? v1t('已完整') : r?.status === 'unconnected' ? v1t('保存记录还没接通') : r?.status ?? v1t('未提供')), n2: esc(r?.missing_works?.length ?? v1t('未提供'))})}</p>
 <div class="ws-actions">${wsBtn(v1t('准备文献交付'), 'data-v7-workflow="prepare"', common || (ready ? '' : v1t('请先完成当前文献的阅读审阅登记')))}</div>
 ${wsAgentDeliveryNote()}
 <p class="wiki-s1-muted">${v1t('单篇的来源获取和 Codex 阅读在「来源与图谱」里每篇论文的「这篇的处理」中做。')}</p>`;
}
// The delivery labels every paper by who made its current screening decision (#589, stage1_deliverable/review_provenance.py:126-139):
// an agent decision (agent adoption, project_agent_analysis.py:307) stays agent-screened until a person records a confirming or overriding one.
function wsAgentDeliveryNote() {
 const agent = (rt.library?.rows || []).filter(row => v1ReviewOfRow(row) === 'agent-unreviewed').length;
 const tag = v1ReviewTag('agent-unreviewed');
 return `<p class="wiki-s1-muted" data-ws-agent-delivery-note>${agent
  ? v1t('已读取的候选里有 {n} 篇的当前筛选决定由代理写下，交付会把它们标为 {tag}，不算你本人已审；你本人记下确认或推翻的筛选决定后才改变。', {n: agent, tag})
  : v1t('交付会按记录标明每篇由谁筛选：代理写下的决定标为 {tag}，不算你本人已审；你本人记下确认或推翻的筛选决定后才改变。', {tag})}</p>`;
}
// ---------- coverage result limits: a query read only in part, confirmed by the researcher with a recorded reason ----------
// The facts (provider total, rows read) and the floor for the reason come from the backend: offers() builds document.truncation
// (project_stage1_coverage.py:132-142) and meaningful_reason / MIN_RATIONALE_CHARS set the floor (project_stage1_coverage.py:19,
// stage1_coverage/rounds.py:17). The page shows them as given (a missing one is 未知, never 0), checks the reason the same way before
// it sends, and the service decides. After the confirmation the round counts as passed by acknowledgment, incomplete: never "complete".
const wsTruncationStatus = v1Lazy({
 'not-truncated': '已读全：provider 报告的总数证明这条查询读完了',
 'truncated': '只读了前面的结果，还没有确认',
 'acknowledged': '靠确认通过、不完整',
 'agent-acknowledged': '代理提交的确认，不算有效确认：仍按只读了前面的结果处理，需要你本人确认'
});
// The totals the backend trusts (stage1_coverage/rounds.py:15 TRUSTED_TOTAL_SOURCES) and the words Core refuses as a reason once the
// reason is lower-cased and reduced to letters and digits (rounds.py:19-39 PLACEHOLDERS, :300-306). test_truncation_ack_shapes.py keeps
// both lists equal to the backend's.
const wsTrustedTotalSources = ['openalex:meta.count'];
const wsAckPlaceholders = ['', 'unknown', 'pending', 'unclear', 'na', 'none', 'todo', 'tbd', 'tbc', 'x', 'ok', 'okay', 'yes', 'fine', 'accepted', 'accept', 'seenote', 'asabove', 'same'];
// The Host page default when the backend sends no minimum (web/projects-coverage.js: rationale_min_chars || 20).
function wsAckMinimum(truncation) {
 const n = truncation && truncation.rationale_min_chars;
 return Number.isSafeInteger(n) && n > 0 ? n : 20;
}
// Mirrors project_stage1_coverage.meaningful_reason and the Host page's meaningfulReason: at least four different non-space characters
// and (three different words or six CJK characters). The backend decides; this only saves a round trip.
function wsAckMeaningful(text) {
 const words = new Set(text.split(/\s+/).map(word => word.replace(/^[.,;:!?()\[\]"']+|[.,;:!?()\[\]"']+$/g, '').toLowerCase()).filter(Boolean));
 const cjk = Array.from(text).filter(ch => ch >= '\u3400' && ch <= '\u9fff').length;
 const distinct = new Set(Array.from(text).filter(ch => !/\s/.test(ch)));
 return distinct.size >= 4 && (words.size >= 3 || cjk >= 6);
}
// '' when the reason may be sent, else the refusal in words. Order: empty, too short, padding, too many bytes (Core allows 1024 UTF-8
// bytes after trimming, stage1_coverage/rounds.py:299-306), a character that cannot be saved.
function wsAckProblem(reason, minimum) {
 const text = typeof reason === 'string' ? reason : '', trimmed = text.trim();
 if (!trimmed) return v1t('请先写理由：为什么只看前面的结果就够了。');
 if (Array.from(trimmed).length < minimum) return v1t('请用至少 {n} 个字符说明为什么前面的结果就够了。', {n: minimum});
 if (!wsAckMeaningful(text)) return v1t('请用几个词或几句话写清理由，不要重复同一个字符。');
 if (wsAckPlaceholders.includes(Array.from(trimmed.toLowerCase()).filter(ch => /[\p{L}\p{N}]/u.test(ch)).join(''))) return v1t('这个理由是占位词（比如 tbd、same），请写具体的原因。');
 if (/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/u.test(text)) return v1t('理由里有不能保存的字符，请改一下。');
 const bytes = new TextEncoder().encode(trimmed).length;
 if (bytes > 1024) return v1t('理由最多 {max} 字节（一个汉字占 3 字节），现在是 {bytes} 字节。', {max: 1024, bytes});
 return '';
}
// The truncated backends the backend listed, when this query can be confirmed; else null. Only a query the provider total proves was
// cut off can be confirmed, and not one where a source with no total filled the cap (rounds.py:234-266, 297).
// An agent-recorded acceptance never counts (rounds.py truncation() -> agent-acknowledged); the researcher can still confirm it.
function wsAckKnown(truncation) {
 if (!truncation || typeof truncation !== 'object' || (truncation.status !== 'truncated' && truncation.status !== 'agent-acknowledged')) return null;
 const known = truncation.known_truncated_backends;
 if (!Array.isArray(known) || !known.length) return null;
 if (wsAckCapped(truncation)) return null;
 return known;
}
// A source with no total read up to the cap: the backend counts the query as truncated before it looks at any receipt (rounds.py:249-252).
function wsAckCapped(truncation) {
 return Number.isSafeInteger(truncation.limit) && Number.isSafeInteger(truncation.unknown_total_result_count) && truncation.unknown_total_result_count >= truncation.limit;
}
// Why a query the backend calls truncated cannot be confirmed, and what is possible instead; null when it can be, or is not truncated.
//  cap  - a source with no total filled the cap. A receipt saying "no" changes nothing (rounds.py:249-252) and the round stays
//         incomplete (rounds.py:178, policy.py:179). There is no way out inside this run: the plan is bound once (run.py:49,
//         rounds.py:312-313, no search may precede it), a planned query's arguments come from the bound plan alone (rounds.py:87-101)
//         and its cap from the service (project_stage1.py:72,308), every round must attempt every planned query (rounds.py:151-170 summary, missing_planned_ids,
//         policy.py:123-126), so another round repeats the same query with the same cap. The only route that changes a query is a new
//         input version with a new plan (project_intake.py:682 revise), which this page does not offer (v1-real-data-gaps-1128 缺口 31).
//         So the page names no round, no rerun and no workaround.
//  none - nothing proves a cut and nothing reached the cap: there is nothing to confirm. A receipt saying "no" makes it not-truncated
//         (rounds.py:259-270; the receipt branch accepts truncated false, project_stage1_coverage.py:285-299).
function wsAckWhy(truncation) {
 if (!truncation || typeof truncation !== 'object' || truncation.status !== 'truncated' || wsAckKnown(truncation)) return null;
 if (wsAckCapped(truncation)) return {
  status: v1t('只读了前面的结果（不能靠确认通过）'),
  reason: v1t('有来源没给 provider 总数，读满了结果上限（{limit} 条），后台无法判断还剩多少，所以不能靠确认通过；这条查询会让本轮保持未完成。', {limit: truncation.limit}),
  next: v1t('这条检索在当前计划下无法通过覆盖门；当前版本没有在已绑定计划上修改这条检索的入口，需要重新规划（新课题或新计划）后再跑。')};
 return {
  status: v1t('还不能判断是否读全（不能靠确认通过）'),
  reason: v1t('没有 provider 总数证明这条被截断，所以没有可确认的截断。'),
  next: v1t('如果确认已读全，用上面的「查询结果是否截断」选「否」并保存。')};
}
// The state word of a query: the table, except for a truncated one that cannot be confirmed, which must not read as "not yet confirmed".
function wsReceiptStatusText(truncation) {
 const why = wsAckWhy(truncation);
 if (why) return why.status;
 return truncation && Object.hasOwn(wsTruncationStatus, truncation.status) ? wsTruncationStatus[truncation.status] : v1t('未知');
}
// The review the Host page sends for this acknowledgment (web/projects-coverage.js:196-197): the backend's list as given, the reason
// as typed. Throws the refusal in words when nothing should be sent. `text` is the page's own text check (realText).
function wsReceiptAckReview(offer, input, text) {
 const truncation = offer && offer.truncation, known = wsAckKnown(truncation);
 if (!known) throw new Error((wsAckWhy(truncation) || {}).reason || v1t('这条查询现在没有需要确认的截断。'));
 const problem = wsAckProblem(input.reason, wsAckMinimum(truncation));
 if (problem) throw new Error(problem);
 if (typeof input.note !== 'string' || !input.note.trim()) throw new Error(v1t('确认时请先填写上面的观察说明。'));
 return {truncated: true, note: text(input.note), truncation_acknowledgment: {truncated_backends: known, rationale: input.reason}};
}
// What the offer list says about a query next to its name, so the state is visible while no offer is open (a write closes the open one).
function wsReceiptStatusNote(offer) {
 const t = offer && offer.operation === 'receipt' && offer.document && offer.document.truncation;
 return t && typeof t.status === 'string' && Object.hasOwn(wsTruncationStatus, t.status) ? ' · ' + esc(wsReceiptStatusText(t)) : '';
}
function wsReceiptLimits(offer) {
 const t = offer && offer.truncation, colon = v1Colon();
 if (!t || typeof t !== 'object') return `<p class="wiki-s1-muted">${v1t('后台没有给出这条查询的结果上限统计，这里不能确认接受截断。')}</p>`;
 const status = wsReceiptStatusText(t);
 const count = n => Number.isSafeInteger(n) ? String(n) : v1t('未知');
 const facts = (Array.isArray(t.provider_facts) ? t.provider_facts : []).map(fact => {
  const total = fact && typeof fact.provider_total === 'object' && fact.provider_total ? fact.provider_total : {};
  // a total the backend does not trust counts as unknown there (rounds.py:210-215), so it is not shown as a number here
  const trusted = total.status === 'reported' && Number.isSafeInteger(total.count) && wsTrustedTotalSources.includes(total.source);
  const shown = trusted ? v1t('{n} 条命中', {n: total.count}) : total.status === 'reported' ? v1t('未知（来源不可信：{source}）', {source: total.source ?? v1t('未知')}) : total.reason ? v1t('未知（原因：{reason}）', {reason: total.reason}) : v1t('未知');
  return `<li>${esc(v1t('{backend}：实际读取 {retrieved} 条，provider 总数 {total}', {backend: fact?.backend ?? v1t('未知'), retrieved: count(fact?.retrieved_count), total: shown}))}</li>`;
 });
 let html = `<div class="ws-limits" data-ws-limits><p><strong>${esc(v1t('结果上限状态'))}</strong>${esc(colon)}${esc(status)}</p>`;
 html += facts.length ? `<ul>${facts.join('')}</ul>` : `<p>${esc(v1t('各检索来源的读取条数和总数'))}${esc(colon)}${esc(v1t('未知'))}</p>`;
 if (Number.isSafeInteger(t.unknown_total_result_count) && t.unknown_total_result_count > 0) html += `<p class="wiki-s1-muted">${esc(v1t('没有 provider 总数的来源共读到 {n} 条（结果上限 {limit}）', {n: t.unknown_total_result_count, limit: count(t.limit)}))}</p>`;
 const accepted = offer.current_receipt && offer.current_receipt.truncation_acknowledgment;
 if (t.status === 'acknowledged' && accepted && typeof accepted === 'object') {
  const lines = (Array.isArray(accepted.truncated_backends) ? accepted.truncated_backends : []).map(row => esc(v1t('{backend} 共 {total} 条，只读了前 {read} 条', {backend: row?.backend ?? v1t('未知'), total: count(row?.provider_total), read: count(row?.retrieved_count)})));
  html += `<p>${lines.join('<br>')}</p><p>${esc(v1t('确认理由'))}${esc(colon)}${esc(accepted.rationale ?? v1t('未知'))}</p><p>${esc(v1t('确认者'))}${esc(colon)}${esc(accepted.acknowledged_by ?? v1t('未知'))}${typeof offer.current_receipt.created_at === 'string' ? ` · ${esc(v1t('确认时间'))}${esc(colon)}${esc(offer.current_receipt.created_at)}` : ''}</p>`;
 } else if (wsAckKnown(t)) {
  const known = wsAckKnown(t);
  const held = rt.overview?.stage1?.coverage_actions?.held === true;
  const lock = wsLock() || (held ? v1t('上一次覆盖写入的结果还不确定，先到操作历史里核对') : '');
  const list = known.map(row => `<li>${esc(v1t('{backend} 共 {total} 条，只读了前 {read} 条', {backend: row?.backend ?? v1t('未知'), total: count(row?.provider_total), read: count(row?.retrieved_count)}))}</li>`);
  html += `<p><strong>${esc(v1t('将确认以下截断'))}</strong></p><ul data-ws-ack-list>${list.join('')}</ul>
  <p class="wiki-s1-muted">${esc(v1t('确认会记录你的身份、上面的总数和读取条数、你的理由；交付和 Stage 2 会写明这一轮靠确认通过、不完整。'))}</p>
  <label><span>${esc(v1t('为什么只看前面的结果就够了？（保留原文）'))}</span><textarea data-v7-ack-reason rows="3" maxlength="1024" required></textarea></label>
  <p class="wiki-s1-muted">${esc(v1t('确认时「观察说明」也要填。'))}</p>
  ${wsBtn(v1t('确认接受只读前面的结果'), 'data-v7-workflow="coverage-ack"', lock, 'hs-button-primary')}`;
 } else if (wsAckWhy(t)) {
  const why = wsAckWhy(t);
  html += `<p data-ws-why-ack>${esc(why.reason)}</p><p class="wiki-s1-muted">${esc(v1t('下一步：{next}', {next: why.next}))}</p>`;
 }
 return html + '</div>';
}
// ---------- end coverage result limits ----------
function wsCoverageDetail() {
 const s = rt.overview.stage1, a = s.coverage_actions, lock = wsLock(), ro = wsReadonly();
 const blockers = (a?.blockers || []).map(x => typeof x === 'string' ? x : x.code);
 const round = a?.offers?.find(o => o.document?.round_number != null)?.document?.round_number;
 return `<p class="wiki-s1-muted">${esc(blockers.length ? v1t('现在卡着：{items}', {items: blockers.map(wsPlain).join(v1t('、'))}) : v1t('暂时没有阻塞记录'))} · ${round == null ? v1t('还没有读到当前是第几轮') : v1t('目前第 {n} 轮', {n: esc(round)})} · <button type="button" class="ws-link" data-s1-tab="synthesis">${v1t('看综合')}</button></p>${wsRaw(blockers)}
 <div class="ws-actions">${wsBtn(v1t('检查当前覆盖与状态'), 'data-v7-workflow="checkpoint"', ro ? v1t('这是历史归档，不能在这里改') : lock || (s.ledger ? '' : v1t('现在还不能做这一步：还没有检索记录')))}</div>
 ${ro ? '' : wsCoverageForm()}<p class="ws-note">${v1t('数量不能代替研究覆盖验收')}</p>`;
}
function wsCoverageForm() {
 const html = realCoverage();
 if (!html) return `<p class="wiki-s1-muted">${v1t('现在没有服务给出的覆盖审阅操作。')}</p>`;
 // A write closes the offer that was open (real-runtime.js realSyncBasis), and its button with it: what happened to the click is shown here.
 const open = rt.coverageIndex != null && rt.overview?.stage1?.coverage_actions?.offers?.[rt.coverageIndex];
 const result = open ? '' : ['coverage-ack', 'coverage-save'].map(name => wsActSlot(`data-v7-workflow="${name}"`, '').html).join('');
 return html.replace('<details class="real-workflow">', '<details class="real-workflow ws-cov" open data-v1-card>').replace('data-v7-workflow="coverage-save"', 'data-v1-write data-v7-workflow="coverage-save"').replace(/<\/details>\s*$/, result + '</details>');
}
// ---------- delivery (8.11) ----------
function wsDeliveryDetail(app) {
 const s = rt.overview.stage1, offer = s.delivery?.offers?.find(o => o.status === 'ready-for-saved-evidence-delivery');
 const lock = wsLock(), ro = wsReadonly(), saved = !!s.delivery?.canonical_package;
 const common = ro ? v1t('这是历史归档，不能在这里改') : lock;
 const checks = wsPhaseRows().filter(r => r.id !== 'delivery');
 const table = `<table class="ws-table"><thead><tr><th scope="col">${v1t('检查项')}</th><th scope="col">${v1t('结果')}</th><th scope="col">${v1t('缺什么')}</th></tr></thead><tbody>${checks.map(r => `<tr><th scope="row">${esc(r.name)}</th><td>${wsTag(r.kind, r.label)}</td><td>${r.kind === 'done' ? '—' : `<span class="ws-amber">${esc(r.reason || v1t('未提供'))}</span>`}</td></tr>`).join('')}</tbody></table>`;
 const context = rt.atlas?.stage2_input;
 return `<div class="ws-actions">${wsBtn(saved ? v1t('重新检查当前交付') : v1t('生成已保存证据的交付'), 'data-live-action="deliver"', common || (offer ? '' : v1t('现在还不能做这一步：还没有可交付的已保存证据')), 'hs-button-primary')}</div>
 <p class="wiki-s1-muted">${v1t('只处理已保存的来源，不是启动检索，也不是自动完成 Stage 1。')}</p>
 <p>${saved ? wsTag('done', v1t('已保存')) + ' ' + v1t('交付已保存，等待审阅') : wsTag('idle', v1t('未开始')) + ' ' + v1t('还没有生成交付')}</p>${table}
 <details class="ws-tech"><summary>${v1t('技术细节：原始检查记录')}</summary><pre>${esc(JSON.stringify(s.progress?.phases ?? null, null, 2))}</pre></details>
 ${wsDecision(app, context, ro)}`;
}
function wsDecision(app, context, ro) {
 const eligible = context?.eligible_for_stage2;
 const choice = app.wikiS1?.wsDecision || '';
 const lock = wsLock();
 const options = [['keep-stage1', v1t('继续补充 Stage 1')], ['hold', v1t('暂缓交接')], ['request-stage2', v1t('申请进入 Stage 2')]];
 const saved = context?.review;
 if (ro) return `<section class="decide ws-decide">${wsArchiveNote()}</section>`;
 if (!context) return `<section class="decide ws-decide"><span class="ws-label">${v1t('你的决定')}</span><h3>${v1t('Stage 1 的交付怎么处理？')}</h3><p class="wiki-s1-muted">${v1t('还没有交付，生成交付以后才能保存审阅记录。')}</p></section>`;
 const reasons = eligible === true ? '' : `<small class="ws-why">${v1t('申请进入 Stage 2 现在灰着：Stage 1 的交接条件还没满足')}</small>`;
 return `<section class="decide ws-decide" data-ws-decision><span class="ws-label">${v1t('你的决定')}</span><h3>${v1t('Stage 1 的交付怎么处理？')}</h3>
 <div class="ws-choices" role="radiogroup" aria-label="${v1t('Stage 1 的交付怎么处理')}">${options.map(([v, l]) => `<label class="choice"><input type="radio" name="ws-decision" value="${v}" data-ws-decision-radio ${choice === v ? 'checked' : ''} ${v === 'request-stage2' && eligible !== true ? 'disabled' : ''}> ${l}</label>`).join('')}</div>${reasons}
 <select data-live-decision hidden aria-hidden="true">${options.map(([v, l]) => `<option value="${v}" ${choice === v ? 'selected' : ''}>${l}</option>`).join('')}</select>
 <label>${v1t('审阅意见')}<textarea data-live-review rows="3" maxlength="4096">${esc(rt.draft)}</textarea></label>
 <p>${v1t('进入资格：{n}', {n: eligible === true ? wsTag('done', v1t('已满足记录的条件')) : wsTag('block', v1t('未满足；申请不会改变这个状态'))})}</p>
 <p class="wiki-s1-muted">${v1t('申请只保存你的审阅意见，不会自动放行，也不会运行下一段。')}</p>
 ${wsBtn(v1t('保存审阅记录'), 'data-live-action="review"', lock || (choice ? '' : v1t('请先选一个')) || (rt.draft && rt.draft.trim() ? '' : v1t('请先写审阅意见')), 'hs-button-primary')}
 <h4>${v1t('已保存的审阅记录')}</h4>${saved ? `<pre class="live-record">${esc(JSON.stringify(saved, null, 2))}</pre>` : `<p class="wiki-s1-muted">${v1t('还没有审阅记录')}</p>`}</section>`;
}

function wsRowDetail(app, row, consent) {
 if (row.id === 'scope') return `<p>${esc(wsScopeSummary())}</p><p class="wiki-s1-muted">${v1t('范围已确认，表单不再修改。要改范围会生成新版本；后台现在还没有这个操作，所以「修改范围」暂时不能点。')}</p>${wsBtn(v1t('修改范围'), 'data-ws-edit-scope', v1t('现在还不能做这一步：后台还没有生成新范围版本的操作'))}`;
 if (row.id === 'planning') return wsPlanDetail(consent);
 if (row.id === 'query') return wsQueryDetail(consent);
 if (row.id === 'screening') return wsScreeningDetail();
 if (row.id === 'reading') return wsReadingDetail();
 if (row.id === 'coverage') return wsCoverageDetail();
 return wsDeliveryDetail(app);
}
function wsRunTab(app) {
 if (!rt.overview?.stage1) return `<section class="wiki-s1-card"><h2>${v1t('运行与操作')}</h2><p class="wiki-s1-muted">${v1t('这里还没有读到本课题的保存记录。')}</p></section>`;
 const state = app.wikiS1, consent = wsHasConsent(), rows = wsPhaseRows();
 const open = state.wsOpen || (state.wsOpen = new Set());
 if (!state.wsOpenInit) { state.wsOpenInit = true; const first = rows.find(r => r.kind === 'wait' || r.kind === 'block' || r.kind === 'run'); if (first) open.add(first.id); }
 const ro = wsReadonly();
 return `<section class="wiki-s1-card ws-run-tab" data-wiki-ops="run" aria-label="${v1t('运行与操作')}">${wsQuota()}${wsAutoRow()}${wsInflight() ? wsInflightNote() : ''}
 ${rt.error ? `<div class="live-error ws-err" role="alert">${wsTag('err', v1t('出错'))} ${esc(wsIsCode(rt.error) ? wsErrorText(rt.error) : rt.error)}<details class="ws-tech"><summary>${v1t('技术细节')}</summary><code>${esc(rt.error)}</code></details></div>` : ''}
 <div class="ws-ps-head"><h3>${v1t('这一段的七步')}</h3><small>${v1t('点一行看明细。按钮能不能点由服务当时给出的可用操作决定，不能点时写原因。')}</small></div>
 <div class="ws-ps" role="list">${rows.map((row, i) => `<details class="ws-ps-row" data-ws-row="${row.id}" ${open.has(row.id) ? 'open' : ''} role="listitem"><summary><span class="ws-dot">${i + 1}</span><b>${row.name}</b>${wsTag(row.kind, row.label)}<span class="ws-result">${esc(wsSummary(row))}</span></summary><div class="ws-detail">${wsRowDetail(app, row, consent)}</div></details>`).join('')}</div>
 <details class="ws-tech"><summary>${v1t('技术细节：原始进度记录')}</summary><pre>${esc(JSON.stringify(rt.overview.stage1.progress ?? null, null, 2))}</pre></details></section>`;
}

// Backend codes never appear as body text (DESIGN 2.6, 8.0); the raw value stays in technical details.
const wsCodeWords = v1Lazy({'saved-import-bytes-recorded':'已获取（保存了原文字节）', 'saved-import-intent-recorded':'已获取（保存了导入记录）',
 'not-started':'还没开始', 'available':'可以做', 'unavailable':'现在不能做', 'blocked':'被拦下', 'held':'暂停待处理', 'failed':'失败',
 'saved':'已保存', 'pending':'待处理', 'required':'需要先做', 'recorded':'已记录', 'unknown':'未提供'});
function wsPlain(value) {
 if (value == null || value === '') return v1t('未提供');
 const text = String(value);
 if (Object.hasOwn(wsCodeWords, text)) return wsCodeWords[text];
 return wsIsCode(text) ? v1t('服务给了原因代码（原值在旁边的「原值」里）') : text;
}
function wsIsCode(text) { return /^[a-z0-9]+(?:[-_.][a-z0-9]+)+$/i.test(String(text ?? '')) && !Object.hasOwn(wsCodeWords, String(text)); }
// The raw value next to any plain sentence that stands in for a code (review P2-2).
function wsRaw(values) {
 const codes = [...new Set((Array.isArray(values) ? values : [values]).filter(v => v != null && wsIsCode(v)).map(String))];
 return codes.length ? `<details class="ws-tech ws-raw"><summary>${v1t('原值')}</summary><code>${codes.map(esc).join('<br>')}</code></details>` : '';
}
// ---------- hooks into the existing Stage 1 results page ----------
function wsOpsActive(app) {
 return wikiS1Active(app) && !!rt.ref && (!!rt.overview?.project || wsReadonly());
}
wikiS1Tabs.ops = '运行与操作';
const wsPrevResults = wikiS1Results;
wikiS1Results = function (app) {
 if (!wsOpsActive(app)) return wsPrevResults(app);
 if (rt.overview?.project && !wsReadonly() && !wsScopeConfirmed()) {
  wikiS1State(app, null);
  return `<section data-wiki-s1 data-wiki-ops-root aria-label="${v1t('确认范围')}">${wsScopePage(app)}</section>`;
 }
 const state = wikiS1State(app, wikiS1Index());
 if (!state.wsTabInit) { state.wsTabInit = true; if (!wikiS1Index()) state.tab = 'ops'; }
 const html = wsPrevResults(app);
 if (state.tab === 'ops') {
  const panel = rt.overview?.stage1 ? wsRunTab(app) : `<section class="wiki-s1-card"><h2>${v1t('运行与操作')}</h2>${wsArchiveNote()}</section>`;
  return html.replace(/(<div role="tabpanel"[^>]*>)[\s\S]*(<\/div>\s*<\/section>\s*)$/, (all, open, close) => open + panel + close);
 }
 if (state.tab === 'sources' && !wikiS1Index()) {
  return html.replace(/(<div role="tabpanel"[^>]*>)[\s\S]*(<\/div>\s*<\/section>\s*)$/, (all, open, close) => open + wsCandidatePanel() + close);
 }
 return html;
};

// The old handlers (real-runtime.js) find their fields with document.querySelector. The hidden old copies
// stay in the document for those handlers, so their selectors are renamed: the handlers can then only reach
// the fields on the new page, whatever the render order is (review P1-1..3, P2-1).
const wsSharedSelectors = ['data-v7-reading-review', 'data-v7-coverage-form', 'data-real-plan', 'data-v7-screen', 'data-v7-screen-note',
 'data-v7-reading-consent', 'data-v7-claim-text', 'data-v7-claim-relation', 'data-v7-claim-level', 'data-v7-claim-section'];
// Gap 12: the old operations panel stays in the document, hidden, because other code reads it. Its buttons carried the same
// data-real-action / data-v7-workflow as the new ones, so a page had two "执行当前查询". The hidden copies are renamed like the
// forms above and lose any write mark: one control per action, and it is the visible one.
const wsRetiredNames = ['data-real-action', 'data-v7-workflow', 'data-live-action'];
function wsRetireOldControls(root) {
 for (const host of root.querySelectorAll('[hidden]')) {
  if (host.closest('[data-wiki-s1]') && !host.closest('.lp-operations') && !host.matches('[data-v7-paper-review],[data-v7-reading-review],section.live-files')) continue;
  for (const node of [host, ...host.querySelectorAll('[data-real-action],[data-v7-workflow],[data-live-action],[data-v1-write]')]) {
   for (const name of wsRetiredNames) if (node.hasAttribute?.(name)) { node.setAttribute(name + '-retired', node.getAttribute(name)); node.removeAttribute(name); }
   node.removeAttribute?.('data-v1-write');
  }
 }
}
// Gap 2: every check box has a name a person (or a script) can read. Almost all sit inside a <label>; one without text gets this.
function wsNameCheckboxes(root) {
 for (const input of root.querySelectorAll('input[type="checkbox"]')) {
  if (input.getAttribute('aria-label') || input.getAttribute('aria-labelledby')) continue;
  const label = input.closest?.('label'), text = String(label?.textContent || input.parentElement?.textContent || '').replace(/\s+/g, ' ').trim();
  if (!text) input.setAttribute('aria-label', v1t('勾选确认'));
 }
}
function wsRetireOldForms(root) {
 for (const name of wsSharedSelectors) {
  for (const node of root.querySelectorAll(`[${name}]`)) {
   if (node.closest('[data-wiki-s1]')) continue;
   node.setAttribute(name + '-retired', node.getAttribute(name));
   node.removeAttribute(name);
  }
 }
}
const wsPrevAfter = v7AfterRender;
v7AfterRender = function (app) {
 wsPrevAfter(app);
 if (!wsOpsActive(app) || !app.el.querySelector('[data-wiki-s1]')) return;
 wsProgLoad();
 // The old operations body is replaced by the new tab; keep it in the DOM (other handlers read it) but hidden.
 for (const node of app.el.querySelectorAll('.lp-operations .lp-ops-body > :not([data-v7-expansion-panel])')) node.hidden = true;
 // Old per-paper blocks live in the saved-output panel; the new paper card replaces them. Keep them mounted, hidden.
 for (const node of app.el.querySelectorAll('[data-v7-paper-review],[data-v7-reading-review]')) node.hidden = true;
 for (const node of app.el.querySelectorAll('[data-wiki-s1-output] section.live-files')) if (/^已保存的检索候选/.test(node.querySelector('h3')?.textContent || '')) node.hidden = true;
 wsRetireOldForms(app.el);
 wsRetireOldControls(app.el);
 wsNameCheckboxes(app.el);
 const slot = app.el.querySelector('[data-ws-expansion-slot]'), expansion = app.el.querySelector('.lp-operations [data-v7-expansion-panel]');
 if (slot && expansion) slot.append(expansion);
 else if (expansion) expansion.hidden = true;
 for (const box of app.el.querySelectorAll('.lp-operations')) box.hidden = ![...box.querySelectorAll('.lp-ops-body > *')].some(node => !node.hidden);
 const scopePage = app.el.querySelector('[data-wiki-ops="scope"]'), shell = app.el.querySelector('[data-wiki-shell]');
 if (scopePage && shell) {
  const info = shell.querySelectorAll('dd');
  if (info.length >= 3) {
   info[0].textContent = v1t('还没有确认范围。确认之前不会检索、不会调用模型');
   info[1].textContent = wsHasConsent() ? v1t('你确认范围后，Stage 1 的检索、筛选、阅读按同意书自动推进') : v1t('你保存范围后，到「运行与操作」逐步授权：先授权一次检索规划');
   info[2].textContent = v1t('等你：确认范围和授权') + ' ';
   info[2].insertAdjacentHTML('beforeend', `<button type="button" class="hs-button" data-ws-go="scope">${v1t('去确认')}</button>`);
  }
  const record = app.el.querySelector('[data-wiki-record]');
 }
};

// ---------- scope confirmation: the existing "confirm" body, then initialization, then optional advance ----------
// The saving button of the consent step cannot be pressed in the first moments after the step opens (double click).
const WS_STEP_DELAY_MS = 600;
async function wsConfirmScope(advance) {
 const p = rt.overview?.project;
 if (!p || wsLock() || wsReadonly()) return;
 const values = liveScopeValues(), note = String(values.note || '').trim();
 const target = Number(values.target), priority = Number(values.priority);
 if (!values.geography || !note || (values.geography === 'specified' && !String(values.geographyValue).trim()) ||
  !Number.isSafeInteger(target) || target < 1 || !Number.isSafeInteger(priority) || priority < 1 || new TextEncoder().encode(note).length > 4096) {
  rt.error = v1t('请先把范围填完整'); livePaint(); return;
 }
 if (typeof realActHintSet === 'function') realActHintSet('ws-confirm=' + (advance ? 'advance' : 'save'));
 await livePost('confirm', {...liveBound(), choices:[{field:'geography', status:values.geography,
  value:values.geography === 'specified' ? String(values.geographyValue).trim() : null, reason:note, user_input:note}],
  formal_target:target, priority_reading_target:priority,
  resource_envelope:'No model or external search authorized by this scope confirmation.',
  budgets:{model_calls:0, seconds:0, search_calls:0, source_reads:0, rounds:0},
  consent:{external_search:false, public_source_read:false, browser_fallback:false}, user_input:note, confirmed:true});
 if (rt.error) return;
 // The old page offered a separate "initialize" button; the new page does it as part of the same click.
 const offer = typeof realInitializationOffer === 'function' ? realInitializationOffer() : null;
 if (offer) {
  if (typeof realActHintSet === 'function') realActHintSet('ws-confirm=' + (advance ? 'advance' : 'save'));
  await livePost('stage1/initialize', {...liveBound(), offer_ref:offer.offer_ref, offer_sha256:offer.offer_sha256, confirmed:true});
  if (rt.error) { rt.error = v1t('范围已保存，但没能建立这个课题的本地记录：{error}', {error: rt.error}); livePaint(); return; }
 }
 if (advance) await wsAdvance();
}

document.addEventListener('click', event => {
 const app = apps[0], target = event.target.closest('[data-ws-confirm],[data-ws-advance],[data-ws-go],[data-ws-draft]');
 if (!target || target.disabled || !wsOpsActive(app)) return;
 event.preventDefault(); event.stopImmediatePropagation();
 if (target.dataset.wsConfirm) {
  const mode = target.dataset.wsConfirm;
  // gaps 3 and 14: the first press only opens the consent step; the save goes out on the press inside it
  if (!target.hasAttribute('data-ws-final') && typeof wsgFormFor === 'function') {
   const form = wsgFormFor(rt.ref);
   form.confirming = mode; form.confirmingAt = Date.now();
   livePaint();
   setTimeout(() => livePaint(), WS_STEP_DELAY_MS + 50); // the saving button is enabled by the repaint
   app.el.querySelector('[data-wsg-confirm-step]')?.scrollIntoView?.({behavior: 'smooth', block: 'center'});
   return;
  }
  // a second press of a double click lands on the new button within a moment of the step opening: it is not a decision
  if (typeof wsgFormFor === 'function' && Date.now() - (wsgFormFor(rt.ref).confirmingAt || 0) < WS_STEP_DELAY_MS) return;
  if (typeof wsgFormFor === 'function') wsgFormFor(rt.ref).confirming = null;
  wsConfirmScope(mode === 'advance');
  return;
 }
 if (target.hasAttribute('data-ws-advance')) { wsAdvance(); return; }
 const go = target.dataset.wsGo;
 if (go === 'scope') app.el.querySelector('[data-ws-consent]')?.scrollIntoView({behavior:'smooth', block:'center'});
 else if (go === 'settings' || go === 'history') app.el.querySelector(`[data-page="${go}"]`)?.click();
 else if (go === 'stage2') app.el.querySelector('[data-stage="2"]')?.click();
}, true);
document.addEventListener('change', event => {
 const app = apps[0];
 if (!wsOpsActive(app) || !app.wikiS1) return;
 const state = app.wikiS1, target = event.target;
 if (target.matches('[data-ws-consent-check]')) {
  state.wsConsentOk = target.checked;
  wsPatchScopeButtons(app);
 } else if (target.matches('[data-ws-check]')) {
  state.wsChecks = {...state.wsChecks, [target.dataset.wsCheck]:target.checked};
  livePaint();
 } else if (target.matches('[data-ws-decision-radio]')) {
  state.wsDecision = target.value;
  const select = app.el.querySelector('select[data-live-decision]');
  if (select) select.value = target.value;
  livePaint();
 }
});
document.addEventListener('toggle', event => {
 const row = event.target;
 if (!row.isConnected || !row.matches?.('[data-ws-row]') || !apps[0].wikiS1?.wsOpen) return;
 const set = apps[0].wikiS1.wsOpen;
 row.open ? set.add(row.dataset.wsRow) : set.delete(row.dataset.wsRow);
}, true);

document.addEventListener('input', event => {
 const app = apps[0];
 if (event.target.closest?.('[data-ws-scope-form]') && wsOpsActive(app)) wsPatchScopeButtons(app);
});
document.addEventListener('change', event => {
 if (event.target.matches?.('[data-ws-scope-form] [data-live-geography]') && wsOpsActive(apps[0])) livePaint();
});

// ---------- 8.8 / 8.9 / 8.10: per-paper processing, evidence review, relation names ----------
// Seven relation names from DESIGN 8.9 (the old "不支持" becomes "相互矛盾").
Object.assign(wikiS1Relations, {contradicts:'相互矛盾', pending:'未核对', unclear:'不清楚', unverifiable:'无法核实', context:'只是背景'});
Object.assign(wikiS1Checks, {contradicts:'✕ 相互矛盾', unclear:'? 不清楚', unverifiable:'⊘ 无法核实', context:'· 只是背景'});
const wsPrevCheck = wikiS1Check;
wikiS1Check = function (claim) {
 const base = wsPrevCheck(claim);
 if (base !== 'unchecked') return base;
 const verifier = claim.core_event?.payload?.verifier;
 return verifier?.actor_type === 'human' && claim.locator && ['unclear','unverifiable','context'].includes(claim.relation) ? claim.relation : 'unchecked';
};
const wsScreenNames = v1Lazy({include:'纳入', exclude:'排除', pending:'待定', 'not-screened':'未筛选'});
const wsRelationOptions = v1Lazy([['pending','未核对（还没判断）'], ['supports','支持'], ['partial','部分支持'], ['contradicts','相互矛盾'],
 ['unclear','不清楚'], ['unverifiable','无法核实'], ['context','只是背景']]);
const wsNoteGroups = v1Lazy([['分类', [['classification','topic_cluster'],['classification','method'],['classification','geography'],['classification','population'],['classification','data_type'],['classification','domain']]],
 ['内容', [['findings','question'],['findings','method'],['findings','data'],['findings','main_findings'],['findings','limitations']]],
 ['和本课题的关系', [['findings','relevance'],['findings','transferability']]]]);
const wsFieldNames = v1Lazy({topic_cluster:'主题', method:'方法', geography:'地区', population:'研究对象', data_type:'数据类型', domain:'领域',
 question:'研究问题', data:'数据', main_findings:'主要发现', limitations:'局限', relevance:'相关性', transferability:'可迁移性'});

function wsDetailFor(workId) {
 const d = rt.paperDetail, ledger = rt.overview?.stage1?.ledger?.state_sha256;
 return d && workId && realCurrent(d) && d.binding?.ledger_state_sha256 === ledger && d.row?.work_id === workId ? d : null;
}
// Only an explicit false counts: a project without saved settings is not one that refused.
function wsSourceConsentOff() { return rt.overview?.project?.settings?.consent?.public_source_read === false; }
// Values of source_status in a candidate row (project_stage1_library.py): not-acquired, saved-import-bytes-recorded,
// saved-import-intent-recorded, pending, or the outcome of the last source attempt (stage1_ledger/sources.py).
const wsSourceStatusWords = v1Lazy({'not-acquired': '还没取源', 'saved-import-bytes-recorded': '已保存来源（含原文字节）', 'saved-import-intent-recorded': '已记录导入，原文字节还没保存',
 pending: '取源进行中，还没有结果', available: '已取到可读来源', rate_limited: '来源网站限流（429），稍后再取', not_found: '来源不存在（404 或 410）',
 http_error: '来源网站返回了错误', network_error: '网络没连上，没取到', parse_error: '取到了，但解析失败'});
function wsSourceStatusCell(value) {
 if (value == null || value === '') return esc(v1t('未提供'));
 const text = String(value), known = Object.hasOwn(wsSourceStatusWords, text);
 return `${esc(known ? wsSourceStatusWords[text] : wsPlain(text))}<details class="ws-tech ws-raw"><summary>${v1t('原值')}</summary><code>${esc(text)}</code></details>`;
}
function wsLibraryRowFor(workId) { return (rt.library?.rows || []).find(row => row.work_id === workId); }
function wsSourceState(d) {
 const source = rt.overview?.stage1?.source_execution, jobs = Object.values(source?.jobs || {}).filter(job => job.work_ref === d.row.work_id);
 if (d.reading_offer?.available) return ['done', v1t('已有可读来源'), ''];
 const status = d.row.source_status;
 if (status === 'saved-import-bytes-recorded' || status === 'saved-import-intent-recorded') return ['done', v1t('已获取'), v1t('已保存来源笔记')];
 if (jobs.some(job => job.status && !['saved', 'failed'].includes(job.status))) return ['run', v1t('进行中'), v1t('正在获取')];
 const failures = jobs.filter(job => job.failure?.code || job.followup?.failure?.code);
 if (failures.length) return ['err', v1t('失败'), failures.map((job, i) => `${v1t('第 {n} 次：{n2}', {n: i + 1, n2: wsPlain(job.failure?.code || job.followup?.failure?.code)})}`).join(v1t('；')), failures.map(job => job.failure?.code || job.followup?.failure?.code)];
 return ['idle', v1t('未获取'), ''];
}
// The reading view (rt.readingView) names its paper: a model draft (GET stage1/reading/{output_ref}, project_stage1_claims.py _view)
// by work_id, a saved-source review (GET stage1/source-reading/{work}, project_reading_review.py _source_view) by work_ref.
// A view of another paper is never shown under this one.
function wsReadingViewFor(workId) {
 const view = rt.readingView;
 if (!view || !workId || !realCurrent(view)) return null;
 return (view.source_mode === 'saved-source-review' ? view.work_ref : view.work_id) === workId ? view : null;
}
// This paper's saved model reading draft: the latest read-paper job in the model history (GET models/actions, project_model.py
// _public_job, oldest first) whose work_ref is this paper, with an output_ref and a saved reading draft, made for this project's
// current input version and brief (the Host page, web/projects.js openReadingDraft, and project_stage1_claims.py _draft require the
// same). Its index is what the reading-draft handler of real-runtime.js reads. stale: there is a draft, but of an older input or brief.
const WS_HEX64 = /^[0-9a-f]{64}$/;
function wsReadingDraft(workId) {
 const actions = rt.modelHistory?.actions || [], p = rt.overview?.project;
 let stale = false;
 for (let i = actions.length - 1; i >= 0; i--) {
  const r = actions[i]?.result || actions[i];
  if (r?.operation !== 'read-paper' || r.work_ref !== workId || !WS_HEX64.test(r.output_ref || '') || !WS_HEX64.test(r.reading_draft?.sha256 || '')) continue;
  if (p && (r.project_ref === undefined || r.project_ref === rt.ref) && r.input_version === p.input_version && r.brief_sha256 === p.brief_sha256) return {at: i, stale};
  stale = true;
 }
 return {at: -1, stale};
}
// Where the next page of the model history starts (null: all jobs are on the page). real-runtime.js keeps pages read with
// 「读取更多 Codex 任务」 across refreshes and sets next_offset from the job count.
// The backend's next_offset counts max(jobs, authorizations) (project_model.py history), so it can point past the last job; the job
// count says whether jobs remain unread. next_offset is used only when a reply has no job_count.
function wsHistoryNext() {
 const h = rt.modelHistory;
 if (!h) return null;
 const loaded = (h.actions || []).length;
 if (Number.isInteger(h.job_count)) return h.job_count > loaded ? loaded : null;
 return Number.isInteger(h.next_offset) && h.next_offset > 0 ? h.next_offset : null;
}
function wsReadingDraftMissing(stale) {
 if (!rt.modelHistory) return v1t('现在还不能做这一步：页面没有读到 Codex 任务记录');
 if (stale) return v1t('这篇的阅读草稿是按旧的输入版本或研究简述做的，不能在现在的版本上审阅：要重新运行一次已授权的 Codex 阅读');
 if (wsHistoryNext() !== null) return v1t('页面读到的前 {n} 条 Codex 任务里没有这篇的阅读草稿；后面的任务可以点「读取更多 Codex 任务」接着读', {n: (rt.modelHistory.actions || []).length});
 return v1t('这篇还没有保存的 Codex 阅读草稿：先运行一次已授权的 Codex 阅读');
}
// The history controls under the draft button: the next page while jobs remain unread; once later pages were read and nothing
// remains, reading them again (a job read while it ran keeps that status until its page is read again).
function wsHistoryControls(found, lock) {
 const next = wsHistoryNext(), more = rt.historyMore && rt.historyMore.ref === rt.ref;
 const first = (rt.modelHistory?.wsFirst?.actions || rt.modelHistory?.actions || []).length;
 let html = '';
 if (found && next !== null) html += `<p class="wiki-s1-muted" data-ws-draft-maybe-newer>${v1t('可能还有更新的阅读草稿，在后面的任务记录里')}</p>`;
 if (next !== null) html += wsBtn(v1t('读取更多 Codex 任务'), `data-v7-workflow="history-more" data-v7-index="${next}"`, lock);
 else if (more && first > 0) html += wsBtn(v1t('重新读取后面的 Codex 任务'), `data-v7-workflow="history-more" data-v7-index="${first}"`, lock);
 return html;
}
// Which draft offer each delivered evidence item is reviewed with (wsEvidenceReview): the first offer with the same quote (and source).
// An offer is given to one item only; a second item with the same quote says where its form is (no field name twice on a page).
function wsEvidenceOffers(offers, claims) {
 const used = new Set();
 return claims.map(claim => {
  const at = offers.findIndex(o => o.quote && o.quote === claim.quote && (!o.source_id || o.source_id === claim.source_id));
  if (at < 0) return {at};
  const dup = used.has(at); used.add(at);
  return {at, dup};
 });
}
// The delivered evidence items of a paper the evidence page shows now: its group filter and its check filter (state.check), as
// wikiS1Evidence draws them (wiki-stage1.js).
function wsEvidenceVisibleClaims(state, workId) {
 if (!state || typeof wikiS1VisibleSources !== 'function') return [];
 const row = wikiS1VisibleSources(state).find(item => item.paper?.work_id === workId);
 return (row?.claims || []).filter(claim => state.check === 'all' || wikiS1Check(claim) === state.check);
}
// Offers whose quote matches one of this paper's delivered evidence items shown on the evidence page: those are reviewed beside
// that item. A span whose item the current filter hides keeps its form on the card, so it always has one entry.
function wsDeliveredOffers(offers, workId) {
 return new Set(wsEvidenceOffers(offers, wsEvidenceVisibleClaims(apps[0]?.wikiS1, workId)).map(x => x.at).filter(at => at >= 0));
}
// One form per evidence span the model draft offers (the old realReadingReview form, now on the paper card). The fields keep the
// data-v7-claim-* names the claim-save handler of real-runtime.js reads by index. After a delivery, a span whose quote matches a
// delivered evidence item is reviewed beside that item (wsEvidenceReview, same names); the others stay here, so every span has one entry.
// A span saved in this page session (real-runtime.js realDraftSaved) shows no fields and a disabled button saying why.
function wsDraftEvidence(view, lock, workId) {
 const offers = view.offers || [];
 if (!offers.length) return '';
 const delivered = typeof wikiS1Index === 'function' && wikiS1Index() ? wsDeliveredOffers(offers, workId) : new Set();
 const saved = typeof realDraftSaved === 'function' ? realDraftSaved(view) : new Set();
 const here = offers.map((o, i) => [o, i]).filter(([, i]) => !delivered.has(i));
 const note = delivered.size ? `<p class="wiki-s1-muted" data-ws-draft-evidence-delivered>${v1t('已经有交付：引文和某条交付证据相同的片段，在「证据」页那条证据旁边审阅；其余片段在这里审阅。')}</p>` : '';
 if (!here.length) return note;
 const span = (o, i) => {
  const head = `<summary>${v1t('审阅证据片段 {n}', {n: esc(Number.isInteger(o.evidence_index) ? o.evidence_index + 1 : i + 1)})}`;
  const quote = `<blockquote>${esc(o.quote ?? v1t('未提供'))}</blockquote><p class="wiki-s1-muted">${v1t('来源编号：{n}', {n: esc(o.source_id ?? v1t('未提供'))})}</p>`;
  if (saved.has(o.evidence_index)) return `<details class="ws-evrev" data-ws-span-saved>${head} ${wsTag('done', v1t('已保存'))}</summary>${quote}${wsBtn(v1t('保存这条证据审阅'), `data-v7-workflow="claim-save" data-v7-index="${i}"`, v1t('这条已经保存过；同一条不能再保存'))}</details>`;
  // existing_claim_id only says the draft links this span to a claim already in the ledger (project_model_reading.py checks the link);
  // that claim may be agent-written and unreviewed, and the backend accepts a human review of the span, so the form stays.
  const existing = o.existing_claim_id ? `<p class="wiki-s1-muted" data-ws-span-existing>${v1t('草稿把这段原文关联到记录里已有的一条主张（可能是代理写的，不一定有人审过）。在这里保存，会另记一条你审阅过的主张。')}</p>` : '';
  return `<details class="ws-evrev">${head}</summary>${quote}${existing}
 <label>${v1t('此片段支持或反对的主张')}<textarea data-v7-claim-text="${i}" rows="2" maxlength="4096"></textarea></label>
 <label>${v1t('关系')}<select data-v7-claim-relation="${i}" data-ws-relation>${wsRelationOptions.map(([v, l]) => `<option value="${v}">${l}</option>`).join('')}</select></label>
 <label>${v1t('证据范围')}<select data-v7-claim-level="${i}"><option value="abstract">${v1t('摘要')}</option><option value="full-text">${v1t('全文')}</option></select></label>
 <label>${v1t('章节位置')}<input data-v7-claim-section="${i}" maxlength="4096"></label>
 <label class="ws-check"><input type="checkbox" data-ws-claim-confirm> ${v1t('我已审阅这条证据')}</label>
 ${wsBtn(v1t('保存这条证据审阅'), `data-v7-workflow="claim-save" data-v7-index="${i}" data-ws-needs-claim`, lock || v1t('请先选关系'))}</details>`;
 };
 return `${note}<div class="ws-draft-evidence" data-ws-draft-evidence><h5>${v1t('证据片段审阅')}</h5><p class="wiki-s1-muted">${v1t('每条片段单独保存你核对后的主张和关系；原始输出不变，无法核实就选「无法核实」。')}</p>
 <p class="wiki-s1-muted" data-ws-unsaved-note>${v1t('保存一条后记录会更新、页面重新读取：其他片段里没保存的文字会清空，请一条一条保存。')}</p>
 ${here.map(([o, i]) => span(o, i)).join('')}</div>`;
}
// The draft view was dropped by the refresh after a save (the ledger changed). real-runtime.js reads it once more by itself; until it
// is back, or when that read could not be made, the card says the save went through and how to continue.
function wsDraftAfterSave(workId) {
 const k = typeof realDraftPending === 'function' ? realDraftPending(workId) : null;
 if (!k) return '';
 return `<p class="ws-amber" role="status" data-ws-draft-after-save>${v1t('刚才的保存已经完成。记录更新后，阅读草稿要重新读取；如果下面没有自动出现，请点「审阅这篇的阅读草稿」继续。')}</p>${k.failed ? wsRaw([k.failed]) : ''}`;
}
function wsNotes(workId) {
 const view = wsReadingViewFor(workId);
 if (!view) return wsDraftAfterSave(workId) + `<p class="wiki-s1-muted">${v1t('还没有阅读。')}</p>`;
 const source = view.source_mode === 'saved-source-review', notes = source ? view : view.draft, offer = view.reading_review_offer;
 if (!notes) return `<p class="wiki-s1-muted">${v1t('还没有阅读。')}</p>`;
 const lock = wsLock();
 // notes saved in this page session (real-runtime.js realNotesSavedFor): said on the form, and the save stays disabled
 const notesSaved = typeof realNotesSavedFor === 'function' ? realNotesSavedFor(view) : null;
 const notesSavedText = notesSaved === 'already' ? v1t('这篇的阅读笔记已经登记过了，不用再保存。') : v1t('阅读笔记已保存');
 return `<div class="ws-notes" data-v7-reading-review><p class="wiki-s1-muted">${v1t('原始输出保持不变，只保存你确认的注释；无法核实的字段写「未提供」。')}</p>
 <details><summary>${v1t('查看来源与原文')}</summary><pre class="live-record">${esc(JSON.stringify(source ? {sources:view.sources, claims:view.claims} : view.draft, null, 2))}</pre></details>
 <details open><summary>${v1t('编辑阅读笔记')}</summary>${wsNoteGroups.map(([title, fields]) => `<h5>${title}</h5><div class="ws-grid">${fields.map(([group, key]) => `<label>${wsFieldNames[key]}<textarea rows="2" maxlength="4096" data-v7-note="${group}.${key}" placeholder="${v1t('未提供')}">${esc(notes[group]?.[key] ?? '')}</textarea></label>`).join('')}</div>`).join('')}
 <label class="ws-check"><input type="checkbox" data-v7-reading-confirm data-ws-gate-confirm> ${v1t('我已审阅这些注释；保存不代表 Stage 1 完成')}</label>
 ${notesSaved ? `<p class="wiki-s1-muted" role="status" data-ws-notes-saved="${notesSaved}">${wsTag('done', v1t('已保存'))} ${esc(notesSavedText)}</p>` : ''}
 ${wsBtn(v1t('保存审阅笔记'), 'data-v7-workflow="reading-save" data-ws-needs-confirm' + (offer?.offer_ref && !notesSaved ? '' : ' data-ws-blocked'), lock || (notesSaved ? notesSavedText : !offer?.offer_ref ? v1t('现在还不能做这一步：服务没有给出保存审阅笔记的操作') : v1t('请先勾选「我已审阅这些注释」')))}</details>${source ? '' : wsDraftEvidence(view, lock, workId)}</div>`;
}
function wsPaperProcess(workId) {
 if (!workId) return '';
 const ro = wsReadonly(), d = wsDetailFor(workId), row = wsLibraryRowFor(workId);
 const head = `<section class="ws-process" data-ws-process><h4>${v1t('这篇的处理')}</h4>`;
 if (ro) return head + wsArchiveNote() + '</section>';
 if (!d) {
  const why = row ? '' : v1t('这篇还没有出现在已保存的检索候选里，所以没有可处理的记录');
  return head + `<p class="wiki-s1-muted">${v1t('先读取这篇的保存记录，再做筛选、来源获取和阅读。三件事各自单独做。')}</p>${wsBtn(v1t('读取这篇的处理'), `data-ws-load-paper="${esc(row?.index ?? '')}"`, why || wsLock())}</section>`;
 }
 const lock = wsLock(), current = wsScreenNames[d.row.screening_status] || v1t('未筛选');
 const source = rt.overview.stage1.source_execution, grants = Object.values(source?.grants || {});
 const jobs = Object.values(source?.jobs || {});
 const p = rt.overview.project;
 const allowed = (realActionEnvelope(source) ? grants : []).filter(g => g.work_ref === workId && g.status === 'authorized' && g.input_version === p.input_version && g.brief_sha256 === p.brief_sha256 && g.expires_at * 1000 > Date.now() && !jobs.some(j => j.grant_ref === g.grant_ref));
 const offers = realModelOffers(), reading = offers.filter(o => realReadingExecutable(o) && (!o.work_ref || o.work_ref === workId)), draft = wsReadingDraft(workId), draftAt = draft.at;
 const [sourceKind, sourceLabel, sourceNote, sourceCodes] = wsSourceState(d);
 const offer = rt.sourceOffer && rt.sourceOffer.work_ref === workId ? rt.sourceOffer : null;
 const sourceOff = source ? '' : v1t('来源获取现在不可用');
 const consentOff = wsSourceConsentOff() ? v1t('这个课题保存范围时没有同意读取公开来源，不能取源（范围目前不能修改）') : '';
 return head + `
 <div class="ws-step"><h5>${v1t('筛选决定')} <span class="ws-tag ws-idle">${v1t('现在：{n}', {n: esc(current)})}</span>${v1ReviewTag(v1ReviewOfRow(d.row))}</h5>
  <div class="ws-choices" role="radiogroup" aria-label="${v1t('筛选决定')}">${[['include',v1t('纳入')],['exclude',v1t('排除')],['pending',v1t('待定')]].map(([v, l]) => `<label class="choice"><input type="radio" name="ws-screen" value="${v}" data-ws-screen-radio> ${l}</label>`).join('')}</div>
  <select data-v7-screen hidden aria-hidden="true"><option value="pending">${v1t('待定')}</option><option value="include">${v1t('纳入')}</option><option value="exclude">${v1t('排除')}</option></select>
  <label>${v1t('决定理由（必填，最多 4096 字节）')}<textarea data-v7-screen-note rows="2" maxlength="4096"></textarea></label>
  ${wsBtn(v1t('保存筛选决定'), 'data-v7-workflow="screen" data-ws-needs-screen', lock || v1t('请先选一个'))}<small class="wiki-s1-muted">${v1t('筛选决定只更新这一篇；来源获取和阅读要单独做')}</small></div>
 <details class="ws-step" ${sourceKind === 'run' || sourceKind === 'err' || wsActShown(['v7-workflow=source-preview', 'v7-workflow=source-authorize', 'v7-workflow=source-execute']) ? 'open' : ''}><summary><b>${v1t('来源与许可范围')}</b> ${wsTag(sourceKind, sourceLabel)} ${esc(sourceNote)}</summary>${wsRaw(sourceCodes || [])}
  ${sourceKind === 'done' && d.reading_offer?.available ? `<p>${v1t('已有可读来源，不再需要授权。')}</p>` : `
  <div class="ws-actions">${consentOff ? `<p class="ws-blocked" role="status" data-ws-consent-hint>${wsTag('block', v1t('不能取源'))} ${v1t('这个课题没有同意读取公开来源：不能取源、不能读全文，也就没有证据。不用点下面的按钮。')}</p>` : ''}${wsBtn(v1t('查看公开来源获取条件'), 'data-v7-workflow="source-preview"', lock || consentOff || sourceOff)}</div>
  ${offer ? `<p>${v1t('来源获取条件：{n}', {n: esc(wsPlain(offer.status || offer.blocked_reason || offer.refusal))})}</p><details class="ws-tech"><summary>${v1t('技术细节：来源与许可范围原文')}</summary><pre>${esc(JSON.stringify(offer, null, 2))}</pre></details>
  <section class="ws-grant"><span class="ws-label">${v1t('授权：公开来源获取')}</span><p><b>${v1t('会做：')}</b>${v1t('只读取这一份公开来源。')}<b>${v1t('不会做：')}</b>${v1t('不读别的来源、不调用模型。')}</p>${wsBtn(v1t('授权此公开来源获取'), 'data-v7-workflow="source-authorize"', lock || consentOff || sourceOff || (offer.runner_connected === true && offer.offer_ref && offer.offer_sha256 ? '' : v1t('不在授权范围：这份来源现在没有可用的获取许可')))}</section>` : ''}
  ${allowed.map(g => `<div class="ws-actions">${wsBtn(v1t('执行已授权来源获取'), `data-v7-workflow="source-execute" data-v7-index="${grants.indexOf(g)}"`, lock || consentOff)}</div>`).join('')}`}
  ${sourceKind === 'err' ? `<p class="ws-amber">${esc(sourceNote)}</p>` : ''}</details>
 <div class="ws-step"><h5>${v1t('Codex 阅读')} <span class="ws-tag ws-idle">${wsReadingViewFor(workId) ? v1t('已有阅读') : v1t('还没有阅读')}</span></h5>
  <p>${v1t('阅读条件：{n}', {n: esc(d.reading_offer?.available ? v1t('已有可读来源') : (d.reading_offer?.blocked_reason ? wsPlain(d.reading_offer.blocked_reason) : v1t('要先获取到可读来源')))})}</p>${d.reading_offer?.available ? '' : wsRaw(d.reading_offer?.blocked_reason)}
  <section class="ws-grant"><span class="ws-label">${v1t('授权：Codex 阅读')}</span><p>${v1t('只读取这份已保存来源；这段说明保存到授权记录，')}<b>${v1t('不会改 Harness 的阅读提示词')}</b>${v1t('。')}</p>${wsModelExpiry('read-paper')}
  <label>${v1t('本次阅读授权说明')}<textarea data-v7-reading-consent rows="2" maxlength="4096" placeholder="${v1t('确认本次只读取这份已保存来源；此说明保存到授权记录。')}"></textarea></label>
  ${wsBtn(v1t('授权一次 Codex 阅读'), 'data-v7-workflow="reading-authorize"', lock || (consentOff ? v1t('这个课题没有同意读取公开来源，读不到来源，所以不能读全文') : realReadingOffer(d) ? '' : v1t('阅读还没有可用的来源或额度')))}
  ${reading.map(o => wsBtn(v1t('运行已授权 Codex 阅读'), `data-v7-workflow="reading-execute" data-v7-index="${offers.indexOf(o)}"`, lock)).join('')}
  ${wsBtn(v1t('审阅已保存来源笔记'), 'data-v7-workflow="source-review"', lock || (d.reading_offer?.available ? '' : v1t('要先获取到可读来源')))}
  ${wsBtn(v1t('审阅这篇的阅读草稿'), `data-v7-workflow="reading-draft" data-v7-work="${esc(workId)}"` + (draftAt >= 0 ? ` data-v7-index="${draftAt}"` : ''), lock || (draftAt >= 0 ? '' : wsReadingDraftMissing(draft.stale)))}
  ${wsHistoryControls(draftAt >= 0, lock)}</section>
  ${wsNotes(workId)}</div>
 <div class="ws-step" data-ws-expansion-slot></div></section>`;
}
// Candidate list shown before a delivery exists (DESIGN 8.8).
function wsCandidatePanel() {
 const library = rt.library, current = rt.paperDetail;
 if (!library?.rows?.length && wsInflight()) return `<section class="wiki-s1-card"><h2>${v1t('来源清单')}</h2>${wsInflightNote()}</section>`;
 if (!library?.rows?.length) return `<section class="wiki-s1-card"><h2>${v1t('来源清单')}</h2>${rt.libraryError ? wsReadError(rt.libraryError) : `<p class="wiki-s1-muted">${v1t('这里还没有检索候选。有了检索规划、查询结果，候选会列在这里；交付生成以后换成正式来源清单。')}</p>`}</section>`;
 const selected = current && realCurrent(current) ? current.row?.work_id : null;
 return `<div class="wiki-s1-columns"><section class="wiki-s1-card"><h2>${v1t('已保存的检索候选 · {n}', {n: esc(library.total)})}</h2>
 <p class="wiki-s1-muted">${v1t('这是当前查询的输出，还不是正式交付。来源、阅读和纳入决定要分别审阅。')}</p>${rt.libraryError?.reloaded ? `<p class="wiki-s1-muted" role="status">${v1t('候选列表依据的记录变了，已重新读取第一页。想看更多，请再点「读取更多候选」。')}</p>` : ''}
 <div class="ws-scroll"><table class="ws-table"><thead><tr><th scope="col">${v1t('论文')}</th><th scope="col">${v1t('年份')}</th><th scope="col">${v1t('来源状态')}</th><th scope="col">${v1t('筛选状态')}<small class="ws-col-note" data-ws-latest-only>${v1t('此列只显示最近一次决定，完整记录见单篇')}</small></th></tr></thead><tbody>${library.rows.map(row => `<tr ${row.work_id === selected ? 'class="ws-sel"' : ''}><td><button type="button" class="ws-link" data-real-paper="${esc(row.index)}">${esc(row.title ?? v1t('未提供'))}</button></td><td>${esc(row.year ?? v1t('未提供'))}</td><td>${wsSourceStatusCell(row.source_status)}</td><td>${esc(wsScreenNames[row.screening_status] || row.screening_status || v1t('未提供'))}${v1ReviewTag(v1ReviewOfRow(row))}</td></tr>`).join('')}</tbody></table></div>
 ${library.next_offset !== null && library.next_offset !== undefined ? wsBtn(v1t('读取更多候选'), 'data-v7-workflow="library-next"', wsLock()) : ''}</section>
 <section class="wiki-s1-card">${selected ? `<h2>${esc(current.row?.metadata?.title || selected)}</h2>${typeof realHoldActive === 'function' && realHoldActive() ? `<p class="wiki-s1-muted" role="status" data-ws-hold-stale>${v1t('以下是暂停前的记录，作业结束后会重新读取。')}</p>` : ''}${wsPaperProcess(selected)}` : `<h2>${v1t('这篇的处理')}</h2>${rt.paperLoading != null && !rt.paperError ? `<p class="wiki-s1-muted" role="status" data-ws-paper-loading>${wsTag('run')} ${v1t('正在读取这篇的保存记录，通常十几秒到几十秒，请稍等。')}</p>` : rt.paperError ? wsReadError(rt.paperError) : `<p class="wiki-s1-muted">${v1t('点左边一篇论文，才会在这里做筛选、来源获取和阅读。')}</p>`}`}</section></div>`;
}
// The evidence-review fold (DESIGN 8.9). Saving goes through the reading view's evidence offers.
// pick: this item's offer from wsEvidenceOffers over the items on the page; a second item with the same quote gets no second form.
function wsEvidenceReview(claim, workId, pick) {
 const view = wsReadingViewFor(workId), offers = view?.offers || [];
 const {at, dup} = pick && pick.at < offers.length ? pick : wsEvidenceOffers(offers, [claim])[0];
 const scope = ({abstract:v1t('依据摘要'), 'full-text':v1t('依据全文')})[claim.evidence_level];
 const tag = scope ? `<span class="ws-tag ws-idle">${scope}</span>` : '';
 if (wsReadonly()) return tag;
 if (at >= 0 && dup) return `${tag}<p class="wiki-s1-muted" data-ws-evrev-dup>${v1t('这段引文和上面一条证据相同，审阅表单在上面那一条下。')}</p>`;
 if (at >= 0 && (typeof realDraftSaved === 'function' ? realDraftSaved(view) : new Set()).has(offers[at].evidence_index)) return `${tag}<details class="ws-evrev" data-ws-span-saved><summary>${v1t('审阅这条证据')} ${wsTag('done', v1t('已保存'))}</summary>${wsBtn(v1t('保存这条证据审阅'), `data-v7-workflow="claim-save" data-v7-index="${at}"`, v1t('这条已经保存过；同一条不能再保存'))}</details>`;
 if (at < 0) return `${tag}<details class="ws-evrev"><summary>${v1t('审阅这条证据')}</summary><p class="wiki-s1-muted">${v1t('这条证据现在没有可保存的审阅入口：后台只对已读取的阅读输出开放审阅。先在「来源与图谱」里这篇的处理中点「审阅这篇的阅读草稿」。无法核实的字段保持「未提供」。')}</p></details>`;
 const lock = wsLock();
 return `${tag}<details class="ws-evrev" open><summary>${v1t('审阅这条证据')}</summary>
 <label>${v1t('此片段支持或反对的主张')}<textarea data-v7-claim-text="${at}" rows="2" maxlength="4096">${esc(claim.text || '')}</textarea></label>
 <label>${v1t('关系')}<select data-v7-claim-relation="${at}" data-ws-relation>${wsRelationOptions.map(([v, l]) => `<option value="${v}">${l}</option>`).join('')}</select></label>
 <label>${v1t('证据范围')}<select data-v7-claim-level="${at}"><option value="abstract">${v1t('摘要')}</option><option value="full-text">${v1t('全文')}</option></select></label>
 <label>${v1t('章节位置')}<input data-v7-claim-section="${at}" maxlength="4096"></label>
 <label class="ws-check"><input type="checkbox" data-ws-claim-confirm> ${v1t('我已审阅这条证据')}</label>
 ${wsBtn(v1t('保存这条证据审阅'), `data-v7-workflow="claim-save" data-v7-index="${at}" data-ws-needs-claim`, lock || v1t('请先选关系'))}</details>`;
}
const wsPrevEvidence = wikiS1Evidence;
wikiS1Evidence = function (index, state) {
 const html = wsPrevEvidence(index, state);
 const app = apps[0];
 if (!wsOpsActive(app)) return html;
 const row = wikiS1VisibleSources(state).find(item => item.paper.work_id === state.selected);
 if (!row) return html;
 const claims = wsEvidenceVisibleClaims(state, row.paper.work_id);
 const parts = html.split('</article>'), picks = wsEvidenceOffers(wsReadingViewFor(row.paper.work_id)?.offers || [], claims);
 return parts.map((part, i) => i < claims.length ? part + wsEvidenceReview(claims[i], row.paper.work_id, picks[i]) + '</article>' : part).join('');
};
const wsPrevSelected = wikiS1Selected;
wikiS1Selected = function (state) {
 const html = wsPrevSelected(state);
 return wsOpsActive(apps[0]) && state.selected ? html + wsPaperProcess(state.selected) : html;
};

// Loading a paper's record reuses the old click handler by clicking a real element it recognizes.
document.addEventListener('click', event => {
 const button = event.target.closest('[data-ws-load-paper]');
 if (!button || button.disabled) return;
 event.preventDefault(); event.stopImmediatePropagation();
 const probe = document.createElement('button');
 probe.hidden = true; probe.dataset.realPaper = button.dataset.wsLoadPaper;
 apps[0].el.append(probe); probe.click(); probe.remove();
}, true);
// Radio / checkbox gates patch buttons in place so typed text is not lost.
document.addEventListener('change', event => {
 const target = event.target, app = apps[0];
 if (!wsOpsActive(app)) return;
 const patch = (button, reason) => {
  if (!button) return;
  button.disabled = !!reason || button.dataset.v1Gated === '1';
  const why = button.parentElement.querySelector('.ws-why');
  if (why) { why.textContent = reason; why.hidden = !reason; }
 };
 if (target.matches('[data-ws-screen-radio]')) {
  const scope = target.closest('[data-ws-process]'), select = scope.querySelector('select[data-v7-screen]');
  select.value = target.value;
  patch(scope.querySelector('[data-ws-needs-screen]'), wsLock());
 } else if (target.matches('[data-ws-relation]')) {
  const scope = target.closest('.ws-evrev'), confirm = scope.querySelector('[data-ws-claim-confirm]');
  patch(scope.querySelector('[data-ws-needs-claim]'), wsLock() || (target.value === 'pending' ? v1t('请先选关系') : confirm.checked ? '' : v1t('请明确确认已审阅')));
 } else if (target.matches('[data-ws-claim-confirm]')) {
  const scope = target.closest('.ws-evrev'), relation = scope.querySelector('[data-ws-relation]');
  patch(scope.querySelector('[data-ws-needs-claim]'), wsLock() || (relation.value === 'pending' ? v1t('请先选关系') : target.checked ? '' : v1t('请明确确认已审阅')));
 } else if (target.matches('[data-ws-gate-confirm]')) {
  const save = target.closest('.ws-notes').querySelector('[data-ws-needs-confirm]');
  if (!save.hasAttribute('data-ws-blocked')) patch(save, wsLock() || (target.checked ? '' : v1t('请先勾选「我已审阅这些注释」')));
 }
});
// A disabled button swallows the click without a sound (gap 9): its box lets the click through to the wrapper (CSS), and the
// wrapper answers with the reason in the same place the result of a real click would be shown.
document.addEventListener('click', event => {
 const wrap = event.target?.closest?.('.ws-btn');
 if (!wrap || event.target !== wrap || !wsOpsActive(apps[0])) return;
 const button = wrap.querySelector('button[data-v1-write]');
 if (!button || !button.disabled || typeof realActId !== 'function' || typeof realActNotSent !== 'function') return;
 const id = realActId(button);
 if (!id) return;
 realActNotSent(id, '', wsLock() ? 'locked' : 'blocked', wrap.querySelector('.ws-why')?.textContent || '');
}, true);
document.addEventListener('toggle', event => { if (event.target.matches?.('[data-ws-owner]') && event.target.isConnected && apps[0]?.wikiS1) apps[0].wikiS1.wsOwnerOpen = event.target.open; }, true);
document.addEventListener('change', event => { if (event.target.matches?.('[data-ws-owner-check]') && wsOpsActive(apps[0]) && apps[0].wikiS1) { apps[0].wikiS1.wsOwnerOk = event.target.checked; apps[0].wikiS1.wsOwnerRef = rt.ref; livePaint(); } });
document.addEventListener('toggle', event => { if (event.target.matches?.('[data-ws-adv]') && event.target.isConnected) rt.wsAdvOpen = event.target.open; }, true);

// Which request produced the last failure: only a submit (non-GET) refused with 4xx is "rejected" (re-review P2).
let wsLastFailure = null;
const wsPrevRequest = liveRequest;
liveRequest = async function (path, body, ...rest) {
 try { return await wsPrevRequest(path, body, ...rest); }
 catch (error) {
  wsLastFailure = {message:error.message, kind:!body ? 'read' : error.v1Refused ? 'not-sent' : error.status >= 400 && error.status < 500 ? 'refused' : 'submit'};
  throw error;
 }
};
function wsErrorText(code) {
 const kind = wsLastFailure?.message === code ? wsLastFailure.kind : 'unknown';
 if (kind === 'not-sent') return v1t('页面没有发出这次请求（当前语言缺少说明），请切到简体中文再操作。');
 if (kind === 'refused') return v1t('这次操作没有完成，服务拒绝了这次提交；已保存的内容没有丢，原因见下面的技术细节。');
 if (kind === 'submit') return v1t('这次提交没有完成，结果还要核对；不会自动重发，原因见下面的技术细节。');
 if (kind === 'read') return v1t('这次读取没有完成；已经读到的内容没有丢，原因见下面的技术细节。');
 return v1t('这次没有完成；已保存的内容没有丢，原因见下面的技术细节。');
}
